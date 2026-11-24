"""The doctor: checks that the tools, services and model files a pipeline needs are on this machine, and says how
to fix what isn't. Library only -- `acs doctor`, `acs doctor` and the studio's Setup page use it.

A check never raises: an unexpected error becomes a `warn` row. Checks only read; they create nothing."""
from __future__ import annotations

import shlex
import shutil
import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable, Literal

import httpx

from . import hf
from .audio.backend import VoiceError
from .audio.engines import Licence, engine_licence, parse_engine, with_legacy_engine
from .audio.qwen3 import Qwen3Backend
from .audio.sfx import StableAudioBackend
from .hf import LICENCE_URL
from .audio.voicestudio import VoiceStudioBackend
from .comfy.client import combo_options
from .comfy.templates import BUILTIN_DIR, Template, TemplateError, load_template
from .models import AudioConfig, Film, SoundConfig
from .modelsets import FILM_SET, STORY_SET, download_bytes, films_wanted
from .settings import MachineSettings, load_settings

Status = Literal["ok", "missing", "warn", "skipped"]

MACHINE_COMFY_URL = Film.model_fields["comfy_url"].default
MACHINE_AUDIO = AudioConfig()
MACHINE_SOUND_RUNTIME = SoundConfig().runtime
NODE_PACKS = {"UnetLoaderGGUF": "ComfyUI-GGUF"}
CLAUDE_SETUP_URL = "https://docs.claude.com/en/docs/claude-code/setup"
FFMPEG_URL = "https://ffmpeg.org/download.html"
GROUPS = ("Machine", "Tools", "Pictures & video", "Voice", "Sound", "Settings")
GIB = 1024 ** 3
MIN_MEMORY = 32 * GIB
DISK_SPARE = 10 * GIB
# fix texts show in `acs doctor`, on Setup and on Home's first-run list alike: no "above", "below" or "button"
MODELS_FOLDER_FIX = ("Set ComfyUI's models folder on Setup, or run: acs setup models-folder PATH. It's the folder "
                     "holding checkpoints, diffusion_models and loras; Comfy Desktop keeps it in "
                     "~/ComfyUI-Shared/models, or in models inside its ComfyUI folder.")
RECHECK = "then press Re-check."
MACHINE_USES = {"qwen_edit_2511_lightning_2x": "story pictures and cast sheets", "ace_step_15_turbo": "story music",
                "qwen_edit_2509_lightning": "film keyframes and reference sheets",
                "wan22_i2v_14b_lightning": "film videos", "wan22_flf_14b_lightning": "film end-frame videos"}


@dataclass
class CheckResult:
    id: str
    group: str
    label: str
    status: Status
    message: str
    fix: str = ""
    action: str | None = None
    action_args: dict = field(default_factory=dict)
    needed_by: list[str] = field(default_factory=list)
    used_for: str = ""
    note: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class TemplateUse:
    template: str
    needed_by: list[str]
    used_for: str


@dataclass
class DoctorTarget:
    kind: Literal["machine", "film", "story"]
    comfy_url: str
    template_dirs: list[Path]
    templates: list[TemplateUse]
    voice_url: str
    voice_engine: str
    sound_runtime: str | None
    voice_runtime: str = ""
    voice_overrides: list[str] = field(default_factory=list)       # engines named by individual voices
    stages: dict[str, list[str]] = field(default_factory=dict)
    voice_users: list[str] = field(default_factory=list)           # machine: titles of projects using VoiceStudio
    problem: str = ""                                              # machine: the projects couldn't be looked through


def merge_uses(uses: list[TemplateUse]) -> list[TemplateUse]:
    """One entry per template, in first-seen order; a template used twice gets both stage lists and both uses."""
    out: dict[str, TemplateUse] = {}
    for u in uses:
        if u.template in out:
            m = out[u.template]
            m.needed_by += [s for s in u.needed_by if s not in m.needed_by]
            m.used_for = f"{m.used_for}, {u.used_for}"
        else:
            out[u.template] = TemplateUse(u.template, list(u.needed_by), u.used_for)
    return list(out.values())


def _voice_engines(t: DoctorTarget) -> list[tuple[str, object]]:
    """The distinct, parseable engines this target uses (the project's, then each override's), as
    (engine string, parsed Engine). An engine that doesn't parse is skipped."""
    out: list[tuple[str, object]] = []
    for e in [t.voice_engine, *t.voice_overrides]:
        try:
            parsed = parse_engine(e)
        except ValueError:
            continue
        if all(parsed != p for _, p in out):
            out.append((e, parsed))
    return out


def _licence_note(engines: list[str]) -> str:
    seen: list[Licence] = []
    for e in engines:
        lic = engine_licence(e)
        if lic.kind != "commercial" and lic not in seen:
            seen.append(lic)
    return "; ".join(lic.text for lic in seen)


def overrides_in(dirs) -> list[str]:
    """The `engine` named by each voice.yaml found in `dirs` (voice folders); unreadable files are skipped."""
    import yaml
    out: list[str] = []
    for d in dirs:
        try:
            data = yaml.safe_load((Path(d) / "voice.yaml").read_text(encoding="utf-8")) or {}
            e = data.get("engine") if isinstance(data, dict) else None
        except (OSError, yaml.YAMLError):
            continue
        if isinstance(e, str) and e.strip() and e not in out:
            out.append(e)
    return out


# --- targets ---------------------------------------------------------------------------------------------------

def film_target(project) -> DoctorTarget:
    f = project.film
    sound = f.sound.enabled
    return DoctorTarget(
        kind="film", comfy_url=f.comfy_url, template_dirs=[project.root / "workflows", BUILTIN_DIR],
        templates=merge_uses([TemplateUse(f.keyframe_template, ["sheets", "keyframes"], "keyframes and reference sheets"),
                              TemplateUse(f.video_template, ["videos"], "videos"),
                              TemplateUse(f.end_frame_template, ["videos"], "end-frame videos")]),
        voice_url=f.audio.url, voice_engine=f.audio.engine, sound_runtime=f.sound.runtime if sound else None,
        voice_runtime=f.audio.runtime,
        voice_overrides=overrides_in(sorted((project.root / "bible" / "characters").glob("*/voice"))),
        stages={"ffmpeg": ["dialogue", "videos", "sound", "preview", "export"],
                "claude": ["breakdown", "sheets", "voices", "keyframes", "videos", "sound"],
                "comfyui": ["sheets", "keyframes", "videos"], "comfy-nodes": ["sheets", "keyframes", "videos"],
                "voice-runtime": ["voices", "dialogue"] + (["sound"] if sound else []),
                "voicestudio": ["voices", "dialogue"] + (["sound"] if sound else []), "stable-audio": ["sound"] if sound else []})


_PROJECT_LAYOUT = (("films", "film.yaml", "audio", "bible/characters"), ("stories", "story.yaml", "voice", "cast"))


def _is_voicestudio(engine) -> bool:
    try:
        return isinstance(engine, str) and parse_engine(engine).kind == "voicestudio"
    except ValueError:
        return False


def voicestudio_users(root: Path | None) -> tuple[list[str], list[str]]:
    """(titles of the films and stories under root that use a VoiceStudio engine, those engines). A project made
    before the qwen3 runtime names no engine and so uses omnivoice. Unreadable projects are skipped."""
    import yaml
    titles: list[str] = []
    engines: list[str] = []
    if root is None:
        return titles, engines
    for folder, manifest, block, voices in _PROJECT_LAYOUT:
        for path in sorted(Path(root).glob(f"{folder}/*/{manifest}")):
            if path.parent.name.startswith("."):
                continue
            try:
                data = yaml.safe_load(path.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, yaml.YAMLError):
                continue
            if not isinstance(data, dict):
                continue
            cfg = with_legacy_engine(data.get(block))
            own = cfg.get("engine") if isinstance(cfg, dict) else None
            found = [e for e in [own, *overrides_in(sorted((path.parent / voices).glob("*/voice")))]
                     if _is_voicestudio(e)]
            if found:
                titles.append(str(data.get("title") or path.parent.name))
                engines += [e for e in found if e not in engines]
    return titles, engines


def machine_target(root: Path | None = None, *, settings: MachineSettings | None = None) -> DoctorTarget:
    """This machine: the story models always, the film models when films are wanted (a film project under root,
    or film model files already downloaded), and VoiceStudio when a project under root uses it."""
    models_dir = (settings if settings is not None else load_settings()[0]).models_dir
    problem = ""
    try:                                          # the doctor never raises: an unreadable folder becomes a row
        films = films_wanted(root, models_dir)
    except Exception:
        films, problem = False, f"couldn't look through the projects in {root}"
    try:
        users, engines = voicestudio_users(root)
    except Exception:
        users, engines, problem = [], [], f"couldn't look through the projects in {root}"
    names = list(STORY_SET) + (list(FILM_SET) if films else [])
    return DoctorTarget(
        kind="machine", comfy_url=MACHINE_COMFY_URL, template_dirs=[BUILTIN_DIR],
        templates=merge_uses([TemplateUse(n, [], MACHINE_USES.get(n, "")) for n in names]),
        voice_url=MACHINE_AUDIO.url, voice_engine=MACHINE_AUDIO.engine, sound_runtime=MACHINE_SOUND_RUNTIME,
        voice_runtime=MACHINE_AUDIO.runtime, voice_overrides=engines, voice_users=users, problem=problem,
        stages={})


# --- checks ----------------------------------------------------------------------------------------------------

def _version(argv: list[str], timeout: float = 10) -> tuple[bool, str]:
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, str(e)
    lines = ((r.stdout or "") + (r.stderr or "")).strip().splitlines()
    return r.returncode == 0, lines[0].strip() if lines else ""


def _check_ffmpeg(t: DoctorTarget) -> CheckResult:
    row = CheckResult("ffmpeg", "Tools", "ffmpeg", "ok", "", needed_by=t.stages.get("ffmpeg", []),
                      used_for="audio, previews, renders and exports")
    absent = [n for n in ("ffmpeg", "ffprobe") if shutil.which(n) is None]
    ok, version = (False, "") if absent else _version(["ffmpeg", "-version"])
    if not absent and ok:
        row.message = version
        return row
    row.status = "missing"
    row.message = f"not found: {', '.join(absent)}" if absent else f"ffmpeg doesn't run: {version}"
    if shutil.which("brew"):
        row.fix, row.action = "Install it with Homebrew on Setup, or run: brew install ffmpeg.", "ffmpeg"
    else:
        row.fix = f"Install ffmpeg from {FFMPEG_URL}, {RECHECK}"
    return row


def _check_claude(t: DoctorTarget) -> CheckResult:
    row = CheckResult("claude", "Tools", "Claude CLI", "ok", "", needed_by=t.stages.get("claude", []),
                      used_for="the brain: breakdowns, writing and reviews",
                      note="login isn't checked; a logged-out CLI fails on the first brain call")
    ok, version = (False, "not found") if shutil.which("claude") is None else _version(["claude", "--version"])
    if ok:
        row.message = version
        return row
    row.status, row.message = "missing", f"claude: {version or 'did not run'}"
    row.fix = f"Install Claude Code from {CLAUDE_SETUP_URL} and log in, {RECHECK}"
    return row


def _object_info(url: str, transport) -> tuple[dict | None, str]:
    try:
        with httpx.Client(base_url=url.rstrip("/"), timeout=5, transport=transport) as c:
            r = c.get("/object_info")
        if r.status_code != 200:
            return None, f"ComfyUI at {url} answered {r.status_code}"
        body = r.json()
    except httpx.HTTPError as e:
        return None, f"ComfyUI isn't answering at {url} ({type(e).__name__})"
    except httpx.InvalidURL as e:                # a malformed comfy_url is not an HTTPError
        return None, f"can't reach ComfyUI at {url}: {e}"
    except ValueError:
        return None, f"ComfyUI at {url} answered with something that isn't JSON"
    if not isinstance(body, dict):
        return None, f"ComfyUI at {url} answered with something that isn't its node list"
    return body, ""


def _system_stats(url: str, transport) -> dict | None:
    try:
        with httpx.Client(base_url=url.rstrip("/"), timeout=5, transport=transport) as c:
            r = c.get("/system_stats")
        body = r.json() if r.status_code == 200 else None
    except (httpx.HTTPError, httpx.InvalidURL, ValueError):
        return None
    return body if isinstance(body, dict) else None


def _check_comfyui(t: DoctorTarget, info: dict | None, why: str) -> CheckResult:
    row = CheckResult("comfyui", "Pictures & video", "ComfyUI", "ok", f"running at {t.comfy_url}",
                      needed_by=t.stages.get("comfyui", []), used_for="pictures, video and music")
    if info is None:
        row.status, row.message = "missing", why
        row.fix = f"Open Comfy Desktop, {RECHECK}"
    return row


def _templates(t: DoctorTarget) -> list[tuple[TemplateUse, Template | None, str]]:
    out = []
    for u in t.templates:
        try:
            out.append((u, load_template(u.template, t.template_dirs), ""))
        except TemplateError as e:
            out.append((u, None, str(e)))
        except Exception as e:  # a broken manifest or workflow file must not stop the other checks
            out.append((u, None, f"can't read the template files: {e}"))
    return out


def _check_nodes(t: DoctorTarget, info: dict | None, loaded, comfy_base: Callable[[], Path | None]) -> CheckResult:
    row = CheckResult("comfy-nodes", "Pictures & video", "Custom nodes", "ok", "every node the templates use is there",
                      used_for="pictures, video and music")
    if info is None:
        row.status, row.message = "skipped", "ComfyUI isn't running"
        return row
    missing: dict[str, list[str]] = {}
    stages: list[str] = []
    for use, tmpl, _ in loaded:
        if tmpl is None:
            continue
        for node in tmpl.requires_nodes:
            if node not in info:
                missing.setdefault(node, []).append(use.template)
                stages += [s for s in use.needed_by if s not in stages]
    if not missing:
        return row
    row.status = "missing"
    row.message = "; ".join(f"{n} (for {', '.join(ts)})" for n, ts in missing.items())
    packs = list(dict.fromkeys(NODE_PACKS[n] for n in missing if n in NODE_PACKS))
    steps = ([f"In Comfy Desktop, install {' and '.join(packs)} from the Manager"] if packs else []) + \
            (["update Comfy Desktop (built-in nodes are missing)"] if any(n not in NODE_PACKS for n in missing) else [])
    step = "; ".join(steps)
    row.fix = step[0].upper() + step[1:] + ", then restart ComfyUI."
    if "UnetLoaderGGUF" in missing:
        from .comfy_install import manual_commands
        base = comfy_base()
        if base is not None and (base / "custom_nodes" / "ComfyUI-GGUF").exists():
            row.fix = "Restart Comfy Desktop to load ComfyUI-GGUF, then press Re-check."     # installed, not loaded
        elif base is not None:
            row.action, row.action_args = "gguf-nodes", {"dir": str(base)}
            row.fix = (f"Install ComfyUI-GGUF on Setup, or run: acs setup gguf-nodes --comfy {shlex.quote(str(base))}. "
                       "Then restart Comfy Desktop.")
        else:
            row.fix += " Or in Terminal: " + "; ".join(manual_commands())
    row.needed_by = stages
    return row


def _present(m: dict, info: dict | None, models_dir: str | None) -> bool | None:
    """True/False when known, None when it can't be told."""
    if info is not None:
        opts = combo_options(info, m["node"], m["input"])
        if opts is not None:
            return m["file"] in opts
    if models_dir:
        return (Path(models_dir) / m["folder"] / m["file"]).is_file()
    return None                                # can't tell: ComfyUI is down, or runs but can't list this file


def _check_models(use: TemplateUse, tmpl: Template | None, error: str, info: dict | None,
                  models_dir: str | None) -> CheckResult:
    row = CheckResult(f"models:{use.template}", "Pictures & video", f"Models · {tmpl.title if tmpl else use.template}",
                      "ok", "", needed_by=list(use.needed_by), used_for=use.used_for)
    if tmpl is None:
        row.status, row.message = "missing", error
        if error.startswith("can't read the template files"):
            row.fix = "Fix the template's files in the project's workflows folder, or switch to a built-in template."
        else:
            row.fix = f"Choose a template that exists in the project's settings; there is no '{use.template}'."
        return row
    known = [(m, _present(m, info, models_dir)) for m in tmpl.requires_models]
    gone = [m for m, here in known if here is False]
    if gone:
        size = sum(int((m.get("source") or {}).get("bytes", 0)) for m in gone)
        row.status = "missing"
        row.message = f"missing {', '.join(m['folder'] + '/' + m['file'] for m in gone)}" + \
                      (f" (≈ {size / 1e9:.1f} GB)" if size else "")
        if all(m.get("source") for m in gone):
            get = f"acs setup models --template {use.template}"
            row.fix = (f"Download them on Setup, or run: {get}." if models_dir
                       else f"{MODELS_FOLDER_FIX} Then download them on Setup, or run: {get}.")
            row.action, row.action_args = "models", {"templates": [use.template], "bytes": size, "files": len(gone)}
        else:
            row.fix = " ".join(f"Put {m['file']} in the {m['folder']} folder inside ComfyUI's models folder."
                               for m in gone)
        if info is not None:
            row.note = "if ComfyUI still doesn't list a file after downloading, restart ComfyUI"
        return row
    if any(here is None for _, here in known):
        row.status = "warn"
        if info is None:
            row.message = "can't tell — ComfyUI isn't running and the models folder isn't set"
            row.fix = MODELS_FOLDER_FIX
        else:
            node = next(m["node"] for m, here in known if here is None)
            row.message = f"can't tell until {node} is installed or the models folder is set"
            row.fix = f"Install the missing custom node (see Custom nodes). Or: {MODELS_FOLDER_FIX}"
        return row
    row.message = f"all {len(known)} files present"
    return row


def _check_voice_runtime(t: DoctorTarget) -> CheckResult:
    row = CheckResult("voice-runtime", "Voice", "Voice runtime", "ok", "", needed_by=t.stages.get("voice-runtime", []),
                      used_for="voices and the take check")
    used = [e for e, p in _voice_engines(t) if p.kind == "qwen3"]
    if not used:
        row.status, row.message = "skipped", "no voice uses qwen3"
        return row
    row.note = _licence_note(used)
    backend = Qwen3Backend(t.voice_runtime, timeout_s=20)
    try:
        backend.check("qwen3")
        row.message = f"installed at {t.voice_runtime}"
    except VoiceError:
        row.status, row.message = "missing", f"not installed at {t.voice_runtime}"
        row.fix = "Install it on Setup, or run: acs setup voice."
        row.action, row.action_args = "voice", {"dir": t.voice_runtime}
    finally:
        backend.close()
    return row


def _check_voicestudio(t: DoctorTarget, transport) -> CheckResult:
    row = CheckResult("voicestudio", "Voice", "VoiceStudio", "ok", "", needed_by=t.stages.get("voicestudio", []),
                      used_for="voices")
    used = [e for e, p in _voice_engines(t) if p.kind == "voicestudio"]
    if not used:
        row.status = "skipped"
        row.message = "no story or film uses VoiceStudio" if t.kind == "machine" else "no voice uses VoiceStudio"
        return row
    row.note = _licence_note(used)
    engine = used[0]
    who = f"used by {_some(t.voice_users)}" if t.voice_users else ""
    row.message = f"engine '{engine}' ready at {t.voice_url}" + (f", {who}" if who else "")
    try:
        VoiceStudioBackend(t.voice_url, timeout_s=3, transport=transport, max_busy_retries=0).check(engine)
    except VoiceError as e:
        row.status, row.message = "missing", e.message + (f" ({who})" if who else "")
        row.fix = (f"Open the VoiceStudio app, {RECHECK}" if "is not running" in e.message or "timed out" in e.message
                   else f"Install or turn on the '{engine}' engine in VoiceStudio, {RECHECK}")
    return row


def _some(names: list[str], most: int = 3) -> str:
    """'A, B, C' -- at most `most` names, then 'and N more'."""
    shown = ", ".join(names[:most])
    return shown + (f" and {len(names) - most} more" if len(names) > most else "")


def _check_stable_audio(t: DoctorTarget) -> CheckResult:
    row = CheckResult("stable-audio", "Sound", "Stable Audio", "ok", "", needed_by=t.stages.get("stable-audio", []),
                      used_for="ambience and sound effects")
    if t.sound_runtime is None:
        row.status, row.message = "skipped", "sound is off"
        return row
    row.note = f"accept the model licence once at {LICENCE_URL} (the first sound downloads ≈ 3.3 GB)"
    problems = StableAudioBackend(t.sound_runtime).check()
    if problems:
        row.status, row.message = "missing", f"not installed at {t.sound_runtime}"
        row.fix = "Install it on Setup, or run: acs setup stable-audio."
        row.action, row.action_args = "stable-audio", {"dir": t.sound_runtime}
        return row
    reason = hf.sound_ready(t.sound_runtime)
    if reason == hf.NOT_SIGNED_IN:
        row.status, row.message = "missing", f"installed at {t.sound_runtime}, not signed in to Hugging Face"
    elif reason:
        row.status, row.message = "missing", f"installed at {t.sound_runtime}, licence not accepted yet"
    else:
        row.message = f"installed at {t.sound_runtime}"
        return row
    row.fix = "Accept the licence and sign in to Hugging Face on Setup, or run: acs setup huggingface."
    row.action, row.action_args = "huggingface", {"licence_url": hf.LICENCE_URL, "tokens_url": hf.TOKENS_URL}
    return row


def _memsize() -> int:
    r = subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True, text=True, timeout=5,
                       stdin=subprocess.DEVNULL)
    return int(r.stdout.strip())


def _check_memory(memsize: Callable[[], int]) -> CheckResult:
    row = CheckResult("memory", "Machine", "Memory", "ok", "", used_for="running the picture, music and video models")
    try:
        total = memsize()
    except (OSError, ValueError, subprocess.SubprocessError):
        row.status, row.message = "skipped", "can't tell how much memory this Mac has"
        return row
    gb = round(total / GIB)
    if total >= MIN_MEMORY:
        row.message = f"{gb} GB"
    else:
        row.status, row.message = "warn", f"{gb} GB — stories may be slow; films won't fit"
        row.note = "32 GB or more is recommended"
    return row


def _existing(p: Path) -> Path:
    while not p.exists() and p != p.parent:
        p = p.parent
    return p


def _check_disk(need: int, models_dir: str | None, disk_free: Callable[[Path], int]) -> CheckResult:
    row = CheckResult("disk", "Machine", "Free disk space", "ok", "", used_for="downloading the models")
    where = _existing(Path(models_dir).expanduser()) if models_dir else Path.home()
    free = disk_free(where)
    if free >= need + DISK_SPARE:
        row.message = f"{free / 1e9:.1f} GB free" + (f"; the downloads need {need / 1e9:.1f} GB" if need else "")
        return row
    row.status = "warn"
    row.message = f"{free / 1e9:.1f} GB free; the downloads need {need / 1e9:.1f} GB plus 10 GB to spare"
    row.fix = "Free up space on this disk, or set a models folder on a bigger disk."
    return row


def _check_models_folder(comfy_models: Callable[[], Path | None]) -> CheckResult:
    """Only while the models folder isn't set: offer Comfy Desktop's own when it can be found."""
    row = CheckResult("models-folder", "Settings", "Models folder", "warn", "not set",
                      used_for="where the models are downloaded: ComfyUI's own models folder", fix=MODELS_FOLDER_FIX)
    models = comfy_models()
    if models is not None:
        row.message = f"not set; Comfy Desktop's is {models}"
        row.fix = f"Use {models} on Setup, or run: acs setup models-folder {shlex.quote(str(models))}."
        row.action, row.action_args = "models-folder", {"dir": str(models)}
    return row


def _safe(id_: str, group: str, label: str, fn: Callable[[], CheckResult | list[CheckResult]]) -> list[CheckResult]:
    try:
        out = fn()
    except Exception as e:  # a check must never take the page down
        return [CheckResult(id_, group, label, "warn", f"couldn't check: {e}")]
    return out if isinstance(out, list) else [out]


def run_checks(target: DoctorTarget, *, settings: tuple[MachineSettings, str | None] | None = None,
               transport: httpx.BaseTransport | None = None, memsize: Callable[[], int] | None = None,
               disk_free: Callable[[Path], int] | None = None, home: Path | None = None) -> list[CheckResult]:
    machine, problem = settings if settings is not None else load_settings()
    info, why = _object_info(target.comfy_url, transport)
    loaded = _templates(target)
    asked: list[dict | None] = []

    def stats() -> dict | None:                 # asked at most once, and only by a row that needs it
        if not asked:
            asked.append(_system_stats(target.comfy_url, transport))
        return asked[0]

    def comfy_base() -> Path | None:
        from .comfy_install import find_comfy_base
        return find_comfy_base(stats(), home or Path.home())

    def comfy_models() -> Path | None:
        from .comfy_install import find_models_dir
        return find_models_dir(stats(), home or Path.home())

    out: list[CheckResult] = []
    out += _safe("ffmpeg", "Tools", "ffmpeg", lambda: _check_ffmpeg(target))
    out += _safe("claude", "Tools", "Claude CLI", lambda: _check_claude(target))
    out += _safe("comfyui", "Pictures & video", "ComfyUI", lambda: _check_comfyui(target, info, why))
    out += _safe("comfy-nodes", "Pictures & video", "Custom nodes",
                 lambda: _check_nodes(target, info, loaded, comfy_base))
    for use, tmpl, err in loaded:
        out += _safe(f"models:{use.template}", "Pictures & video", f"Models · {use.template}",
                     lambda use=use, tmpl=tmpl, err=err: _check_models(use, tmpl, err, info, machine.models_dir))
    out += _safe("voice-runtime", "Voice", "Voice runtime", lambda: _check_voice_runtime(target))
    out += _safe("voicestudio", "Voice", "VoiceStudio", lambda: _check_voicestudio(target, transport))
    out += _safe("stable-audio", "Sound", "Stable Audio", lambda: _check_stable_audio(target))
    if target.kind == "machine":
        out += _safe("memory", "Machine", "Memory", lambda: _check_memory(memsize or _memsize))
        films = any(u.template in FILM_SET for u in target.templates)
        out += _safe("disk", "Machine", "Free disk space", lambda: _check_disk(
            download_bytes(machine.models_dir, target.voice_runtime, target.sound_runtime, films=films),
            machine.models_dir, disk_free or (lambda p: shutil.disk_usage(p).free)))
    if not machine.models_dir:
        out += _safe("models-folder", "Settings", "Models folder", lambda: _check_models_folder(comfy_models))
    if target.problem:
        out.append(CheckResult("projects", "Settings", "Projects folder", "warn", target.problem,
                               fix=f"Check that ACS may read that folder, {RECHECK}"))
    if problem:
        out.append(CheckResult("settings", "Settings", "Settings file", "warn", problem,
                               fix="Fix or delete the settings file, then set the models folder again."))
    return out


# --- printing (acs doctor / acs doctor) -----------------------------------------------------------------

_MARK = {"ok": "[green]✓[/green]", "missing": "[red]✗[/red]", "warn": "[yellow]![/yellow]", "skipped": "[dim]–[/dim]"}


def print_results(results: list[CheckResult], console) -> int:
    """Print the checks grouped, return the exit code: 1 when anything a run needs is missing."""
    from rich.markup import escape
    from rich.table import Table
    for group in GROUPS:
        rows = [r for r in results if r.group == group]
        if not rows:
            continue
        table = Table(title=group, title_justify="left", show_header=False, expand=True)
        for col in ("", "check", "found", "fix"):
            table.add_column(col)
        for r in rows:
            found = escape(r.message) + (f"\n[dim]{escape(r.note)}[/dim]" if r.note else "")
            table.add_row(_MARK[r.status], escape(r.label), found, escape(r.fix))
        console.print(table)
    missing = [r for r in results if r.status == "missing"]
    console.print(f"[red]{len(missing)} missing[/red]" if missing else "[green]everything needed is here[/green]")
    return 1 if missing else 0
