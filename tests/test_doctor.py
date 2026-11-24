import json
import os
import stat
from pathlib import Path

import httpx
import pytest

from filmkit import doctor
from filmkit.doctor import CheckResult, DoctorTarget, TemplateUse, film_target, machine_target, run_checks
from filmkit.comfy.templates import BUILTIN_DIR
from filmkit.scaffold import DEFAULT_TEMPLATES, init_project
from filmkit.project import Project
from filmkit.settings import MachineSettings


def stub(bin_dir: Path, name: str, out: str = "", code: int = 0) -> None:
    p = bin_dir / name
    p.write_text(f"#!/bin/sh\necho '{out}'\nexit {code}\n")
    p.chmod(p.stat().st_mode | stat.S_IEXEC)


@pytest.fixture
def tools(tmp_path, monkeypatch):
    """A PATH holding only stub tools; returns the bin dir."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    monkeypatch.setenv("PATH", str(bin_dir))
    return bin_dir


def object_info(templates: list[str], *, drop_node=None, drop_file=None) -> dict:
    """An /object_info body that satisfies every node and model of these built-in templates."""
    from filmkit.comfy.templates import load_template
    info: dict = {}
    for name in templates:
        t = load_template(name, [BUILTIN_DIR])
        for node in t.requires_nodes:
            if node != drop_node:
                info.setdefault(node, {"input": {"required": {}}})
        for m in t.requires_models:
            node = info.setdefault(m["node"], {"input": {"required": {}}})
            opts = node["input"]["required"].setdefault(m["input"], [[]])[0]
            if m["file"] != drop_file and m["file"] not in opts:
                opts.append(m["file"])
    return info


def transport(info=None, engines=None, comfy_status=200, comfy_body=None):
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/object_info":
            if info is None and comfy_body is None:
                raise httpx.ConnectError("refused")
            return httpx.Response(comfy_status, content=comfy_body if comfy_body is not None else json.dumps(info))
        if req.url.path == "/engines/tts":
            if engines is None:
                raise httpx.ConnectError("refused")
            return httpx.Response(200, json={"backends": engines})
        return httpx.Response(404)
    return httpx.MockTransport(handler)


def target(**kw) -> DoctorTarget:
    base = dict(kind="film", comfy_url="http://comfy", template_dirs=[BUILTIN_DIR],
                templates=[TemplateUse("qwen_edit_2509_lightning", ["sheets", "keyframes"], "keyframes")],
                voice_url="http://voice", voice_engine="omnivoice", sound_runtime=None,
                stages={"ffmpeg": ["preview"], "claude": ["breakdown"], "comfyui": ["keyframes"],
                        "comfy-nodes": ["keyframes"], "voicestudio": ["voices"], "stable-audio": ["sound"]})
    base.update(kw)
    return DoctorTarget(**base)


def by_id(results: list[CheckResult]) -> dict[str, CheckResult]:
    return {r.id: r for r in results}


GOOD_ENGINES = [{"id": "omnivoice", "available": True}]


def test_everything_ok(tools, tmp_path):
    for name in ("ffmpeg", "ffprobe"):
        stub(tools, name, "ffmpeg version 7.1")
    stub(tools, "claude", "2.1.0 (Claude Code)")
    runtime = tmp_path / "sa"
    (runtime / ".venv" / "bin").mkdir(parents=True)
    stub(runtime / ".venv" / "bin", "stable-audio")
    r = by_id(run_checks(target(sound_runtime=str(runtime)), settings=(MachineSettings(models_dir=str(tmp_path)), None),
                         transport=transport(object_info(["qwen_edit_2509_lightning"]), GOOD_ENGINES)))
    assert {k: v.status for k, v in r.items()} == {
        "ffmpeg": "ok", "claude": "ok", "comfyui": "ok", "comfy-nodes": "ok",
        "models:qwen_edit_2509_lightning": "ok", "voice-runtime": "skipped", "voicestudio": "ok",
        "stable-audio": "ok"}
    assert "2.1.0" in r["claude"].message
    assert "login" in r["claude"].note
    assert "huggingface.co" in r["stable-audio"].note
    assert r["models:qwen_edit_2509_lightning"].label == "Models · Qwen Image Edit 2509 Lightning (images)"
    assert r["models:qwen_edit_2509_lightning"].needed_by == ["sheets", "keyframes"]
    assert r["voicestudio"].needed_by == ["voices"]
    assert all(v.fix == "" for v in r.values())


def test_missing_tools_with_and_without_brew(tools):
    res = by_id(run_checks(target(), settings=(MachineSettings(), None), transport=transport()))
    assert res["ffmpeg"].status == "missing" and res["ffmpeg"].action is None
    assert "ffmpeg.org" in res["ffmpeg"].fix
    assert res["claude"].status == "missing" and "claude-code/setup" in res["claude"].fix
    stub(tools, "brew")
    res = by_id(run_checks(target(), settings=(MachineSettings(), None), transport=transport()))
    assert res["ffmpeg"].action == "ffmpeg" and "brew install ffmpeg" in res["ffmpeg"].fix


def test_ffmpeg_needs_ffprobe_too(tools):
    stub(tools, "ffmpeg", "ffmpeg version 7.1")
    res = by_id(run_checks(target(), settings=(MachineSettings(), None), transport=transport()))
    assert res["ffmpeg"].status == "missing" and "ffprobe" in res["ffmpeg"].message


def test_comfy_down_skips_nodes_and_checks_the_models_folder(tools, tmp_path):
    models = tmp_path / "models"
    from filmkit.comfy.templates import load_template
    t = load_template("qwen_edit_2509_lightning", [BUILTIN_DIR])
    for m in t.requires_models[1:]:                      # all but the first file
        (models / m["folder"]).mkdir(parents=True, exist_ok=True)
        (models / m["folder"] / m["file"]).write_bytes(b"x")
    res = by_id(run_checks(target(), settings=(MachineSettings(models_dir=str(models)), None),
                           transport=transport()))
    assert res["comfyui"].status == "missing" and res["comfyui"].fix == "Open Comfy Desktop, then press Re-check."
    assert res["comfy-nodes"].status == "skipped"
    row = res["models:qwen_edit_2509_lightning"]
    first = t.requires_models[0]
    assert row.status == "missing" and first["file"] in row.message
    assert row.action == "models"
    assert row.action_args == {"templates": ["qwen_edit_2509_lightning"], "bytes": first["source"]["bytes"],
                               "files": 1}


def test_comfy_down_and_no_models_folder_is_a_warning(tools):
    res = by_id(run_checks(target(), settings=(MachineSettings(), None), transport=transport()))
    row = res["models:qwen_edit_2509_lightning"]
    assert row.status == "warn" and "models folder" in row.message and row.action is None
    assert row.fix == ("Set ComfyUI's models folder on Setup, or run: acs setup models-folder PATH. It's the "
                       "folder holding checkpoints, diffusion_models and loras; Comfy Desktop keeps it in "
                       "~/ComfyUI-Shared/models, or in models inside its ComfyUI folder.")


def test_comfy_lists_are_the_authority_when_it_runs(tools, tmp_path):
    from filmkit.comfy.templates import load_template
    t = load_template("qwen_edit_2509_lightning", [BUILTIN_DIR])
    gone = t.requires_models[2]["file"]
    info = object_info(["qwen_edit_2509_lightning"], drop_file=gone)
    res = by_id(run_checks(target(), settings=(MachineSettings(models_dir=str(tmp_path)), None),
                           transport=transport(info, GOOD_ENGINES)))
    row = res["models:qwen_edit_2509_lightning"]
    assert row.status == "missing" and gone in row.message
    assert "restart ComfyUI" in row.note


def test_missing_node_names_the_pack(tools):
    info = object_info(["qwen_edit_2509_lightning"], drop_node="UnetLoaderGGUF")
    info.pop("UnetLoaderGGUF", None)
    res = by_id(run_checks(target(), settings=(MachineSettings(), None), transport=transport(info, GOOD_ENGINES)))
    row = res["comfy-nodes"]
    assert row.status == "missing" and "UnetLoaderGGUF" in row.message
    assert "ComfyUI-GGUF" in row.fix and "restart ComfyUI" in row.fix
    assert row.needed_by == ["sheets", "keyframes"]


@pytest.mark.parametrize("status,body", [(500, b"<html>oops</html>"), (200, b"not json"), (200, b"[1, 2]")])
def test_comfy_garbage_is_missing_not_a_crash(tools, status, body):
    res = by_id(run_checks(target(), settings=(MachineSettings(), None),
                           transport=transport(comfy_status=status, comfy_body=body)))
    assert res["comfyui"].status == "missing" and res["comfyui"].message
    assert res["comfy-nodes"].status == "skipped"


def test_custom_template_without_sources_has_no_action(tools, tmp_path):
    wf = tmp_path / "workflows"
    wf.mkdir()
    (wf / "mine.json").write_text("{}")
    (wf / "mine.manifest.yaml").write_text(
        "kind: image\nworkflow: mine.json\nrequires:\n  models:\n"
        "    - {node: X, input: y, file: mine.safetensors, folder: checkpoints}\n")
    res = by_id(run_checks(target(template_dirs=[wf, BUILTIN_DIR], templates=[TemplateUse("mine", ["images"], "pics")]),
                           settings=(MachineSettings(models_dir=str(tmp_path)), None), transport=transport()))
    row = res["models:mine"]
    assert row.status == "missing" and row.action is None
    assert row.fix == "Put mine.safetensors in the checkpoints folder inside ComfyUI's models folder."


def test_unknown_template_is_missing(tools):
    res = by_id(run_checks(target(templates=[TemplateUse("nope", ["videos"], "videos")]),
                           settings=(MachineSettings(), None), transport=transport()))
    assert res["models:nope"].status == "missing" and "nope" in res["models:nope"].message


def test_voicestudio_down_and_engine_missing(tools):
    res = by_id(run_checks(target(), settings=(MachineSettings(), None), transport=transport()))
    assert res["voicestudio"].status == "missing" and "Open the VoiceStudio app" in res["voicestudio"].fix
    res = by_id(run_checks(target(), settings=(MachineSettings(), None),
                           transport=transport(engines=[{"id": "other", "available": True}])))
    assert res["voicestudio"].status == "missing" and "omnivoice" in res["voicestudio"].message
    assert "in VoiceStudio" in res["voicestudio"].fix


def test_stable_audio_missing_and_off(tools, tmp_path):
    res = by_id(run_checks(target(sound_runtime=str(tmp_path / "none")), settings=(MachineSettings(), None),
                           transport=transport()))
    row = res["stable-audio"]
    assert row.status == "missing" and row.action == "stable-audio"
    assert row.action_args == {"dir": str(tmp_path / "none")}
    res = by_id(run_checks(target(sound_runtime=None), settings=(MachineSettings(), None), transport=transport()))
    assert res["stable-audio"].status == "skipped"


def test_stable_audio_installed_but_not_signed_in(tools, tmp_path, monkeypatch):
    from filmkit import hf
    runtime = tmp_path / "sa"
    (runtime / ".venv" / "bin").mkdir(parents=True)
    stub(runtime / ".venv" / "bin", "stable-audio")
    for reason in ("Sign in to Hugging Face on the Setup page", "Accept the Stable Audio licence on the Setup page"):
        monkeypatch.setattr(hf, "sound_ready", lambda r, why=reason: why)
        row = by_id(run_checks(target(sound_runtime=str(runtime)), settings=(MachineSettings(), None),
                               transport=transport()))["stable-audio"]
        assert row.status == "missing" and row.action == "huggingface"
        assert row.fix == "Accept the licence and sign in to Hugging Face on Setup, or run: acs setup huggingface."
        assert "installed" in row.message
    monkeypatch.setattr(hf, "sound_ready", lambda r: None)
    row = by_id(run_checks(target(sound_runtime=str(runtime)), settings=(MachineSettings(), None),
                           transport=transport()))["stable-audio"]
    assert row.status == "ok" and row.action is None


def test_a_raising_check_is_a_warning(tools, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("kaput")
    monkeypatch.setattr(doctor, "_check_claude", boom)
    res = by_id(run_checks(target(), settings=(MachineSettings(), None), transport=transport()))
    assert res["claude"].status == "warn" and "couldn't check: kaput" in res["claude"].message
    assert res["ffmpeg"].status == "missing"                     # the others still ran


def test_broken_settings_adds_a_warning_row(tools):
    res = by_id(run_checks(target(), settings=(MachineSettings(), "x.yaml is not valid settings"),
                           transport=transport()))
    assert res["settings"].status == "warn" and "x.yaml" in res["settings"].message


def test_checks_create_nothing(tools, tmp_path):
    before = sorted(tmp_path.rglob("*"))
    run_checks(target(sound_runtime=str(tmp_path / "sa")),
               settings=(MachineSettings(models_dir=str(tmp_path / "models")), None), transport=transport())
    assert sorted(tmp_path.rglob("*")) == before


def test_film_target(tmp_path):
    init_project(tmp_path / "f", "F", blank=True)
    t = film_target(Project.load(tmp_path / "f"))
    assert t.kind == "film" and t.template_dirs == [tmp_path / "f" / "workflows", BUILTIN_DIR]
    uses = {u.template: u.needed_by for u in t.templates}
    assert uses == {DEFAULT_TEMPLATES["keyframe"]: ["sheets", "keyframes"], DEFAULT_TEMPLATES["video"]: ["videos"],
                    DEFAULT_TEMPLATES["end_frame"]: ["videos"]}
    assert t.stages["ffmpeg"] == ["dialogue", "videos", "sound", "preview", "export"]
    assert t.stages["claude"] == ["breakdown", "sheets", "voices", "keyframes", "videos", "sound"]
    assert t.stages["comfyui"] == ["sheets", "keyframes", "videos"]
    assert t.stages["voicestudio"] == ["voices", "dialogue", "sound"]
    assert t.stages["voice-runtime"] == ["voices", "dialogue", "sound"]
    assert t.stages["stable-audio"] == ["sound"]
    assert t.sound_runtime == "~/stable-audio-3"
    assert t.voice_runtime == "~/qwen3-voice" and t.voice_overrides == []


def test_film_target_sound_off_and_shared_template(tmp_path):
    import yaml
    init_project(tmp_path / "f", "F", blank=True)
    cfg = yaml.safe_load((tmp_path / "f" / "film.yaml").read_text())
    cfg.setdefault("sound", {})["enabled"] = False
    cfg["end_frame_template"] = cfg["video_template"]
    (tmp_path / "f" / "film.yaml").write_text(yaml.safe_dump(cfg))
    t = film_target(Project.load(tmp_path / "f"))
    assert t.sound_runtime is None and t.stages["stable-audio"] == []
    assert [u.template for u in t.templates] == [DEFAULT_TEMPLATES["keyframe"], DEFAULT_TEMPLATES["video"]]
    assert t.templates[1].used_for == "videos, end-frame videos"


def test_machine_target():
    t = machine_target()
    assert t.kind == "machine" and t.stages == {} and t.template_dirs == [BUILTIN_DIR]
    assert [u.template for u in t.templates] == [DEFAULT_TEMPLATES[k] for k in ("story_images", "story_music")]
    assert all(u.needed_by == [] and u.used_for for u in t.templates)
    assert t.comfy_url == doctor.MACHINE_COMFY_URL and t.sound_runtime == doctor.MACHINE_SOUND_RUNTIME


def test_print_results_exit_code(tools):
    from rich.console import Console
    con = Console(record=True, width=160)
    res = run_checks(target(), settings=(MachineSettings(), None), transport=transport())
    assert doctor.print_results(res, con) == 1
    text = con.export_text()
    assert "Tools" in text and "ffmpeg" in text and "Open Comfy Desktop" in text
    ok = [CheckResult(id="x", group="Tools", label="X", status="ok", message="fine")]
    assert doctor.print_results(ok, Console(record=True)) == 0


@pytest.mark.parametrize("manifest,workflow", [
    ("kind: image\nworkflow: mine.json\nrequires: [unclosed\n", "{}"),
    ("kind: image\nworkflow: mine.json\nrequires:\n  models: []\n", "{not json"),
])
def test_broken_custom_template_files_are_a_row_not_a_crash(tools, tmp_path, manifest, workflow):
    wf = tmp_path / "workflows"
    wf.mkdir()
    (wf / "mine.json").write_text(workflow)
    (wf / "mine.manifest.yaml").write_text(manifest)
    res = by_id(run_checks(target(template_dirs=[wf, BUILTIN_DIR], templates=[TemplateUse("mine", ["images"], "pics")]),
                           settings=(MachineSettings(), None), transport=transport()))
    row = res["models:mine"]
    assert row.status == "missing" and row.message and "workflows folder" in row.fix
    assert "ffmpeg" in res and "voicestudio" in res and "comfyui" in res


@pytest.mark.parametrize("url", ["http://127.0.0.1:8188 x", "http://[::1"])
def test_malformed_comfy_url_is_missing_not_a_crash(tools, url):
    out = run_checks(target(comfy_url=url), settings=(MachineSettings(), None), transport=transport())
    res = by_id(out)
    assert res["comfyui"].status == "missing" and "can't reach ComfyUI" in res["comfyui"].message
    assert {"ffmpeg", "claude", "comfy-nodes", "models:qwen_edit_2509_lightning", "voicestudio",
            "stable-audio"} <= set(res)


def test_comfy_cannot_list_a_file_and_no_models_folder_is_a_warning(tools):
    info = object_info(["qwen_edit_2509_lightning"], drop_node="UnetLoaderGGUF")
    info.pop("UnetLoaderGGUF", None)
    res = by_id(run_checks(target(), settings=(MachineSettings(), None), transport=transport(info, GOOD_ENGINES)))
    row = res["models:qwen_edit_2509_lightning"]
    assert row.status == "warn" and "can't tell until UnetLoaderGGUF is installed" in row.message


def test_voice_runtime_row_for_qwen3(tmp_path, tools):
    t = target(voice_engine="qwen3", voice_runtime=str(tmp_path / "nowhere"))
    rows = by_id(run_checks(t, settings=(MachineSettings(), None), transport=transport()))
    vr = rows["voice-runtime"]
    assert vr.status == "missing" and vr.action == "voice" and vr.action_args == {"dir": str(tmp_path / "nowhere")}
    assert vr.fix == "Install it on Setup, or run: acs setup voice." and vr.note == ""
    assert rows["voicestudio"].status == "skipped" and rows["voicestudio"].message == "no voice uses VoiceStudio"


def test_voice_runtime_row_ok_when_the_worker_answers(tmp_path, tools, monkeypatch):
    closed = []

    class Fake:
        def __init__(self, runtime, timeout_s):
            self.runtime = runtime

        def check(self, engine):
            assert engine == "qwen3"

        def close(self):
            closed.append(self.runtime)

    monkeypatch.setattr("filmkit.doctor.Qwen3Backend", Fake)
    t = target(voice_engine="qwen3", voice_runtime="/rt")
    rows = by_id(run_checks(t, settings=(MachineSettings(), None), transport=transport()))
    assert rows["voice-runtime"].status == "ok" and rows["voice-runtime"].message == "installed at /rt"
    assert closed == ["/rt"]


def test_voicestudio_row_and_licence_note_for_omnivoice(tools):
    rows = by_id(run_checks(target(voice_engine="omnivoice", voice_runtime="/x"),
                            settings=(MachineSettings(), None), transport=transport()))
    assert rows["voice-runtime"].status == "skipped" and rows["voice-runtime"].message == "no voice uses qwen3"
    assert rows["voicestudio"].status == "missing" and "CC-BY-NC" in rows["voicestudio"].note


def test_a_voice_override_brings_in_the_other_engine(tmp_path, tools):
    t = target(voice_engine="qwen3", voice_runtime=str(tmp_path / "none"), voice_overrides=["voicestudio:omnivoice"])
    rows = by_id(run_checks(t, settings=(MachineSettings(), None), transport=transport()))
    assert rows["voice-runtime"].status == "missing"
    assert rows["voicestudio"].status == "missing" and "CC-BY-NC" in rows["voicestudio"].note


def test_an_unparseable_engine_is_skipped_not_fatal(tools):
    t = target(voice_engine="", voice_overrides=["  "])
    rows = by_id(run_checks(t, settings=(MachineSettings(), None), transport=transport()))
    assert rows["voice-runtime"].status == "skipped" and rows["voicestudio"].status == "skipped"


# --- model sets, machine rows, plain fixes -----------------------------------------------------------------------

GIB = 1024 ** 3
PLENTY = lambda p: 10 ** 15                                         # noqa: E731


def machine_rows(root, *, memsize=lambda: 64 * GIB, disk_free=PLENTY, models_dir=None, engines=None):
    s = MachineSettings(models_dir=models_dir)
    return by_id(run_checks(machine_target(root, settings=s), settings=(s, None),
                            transport=transport(engines=engines), memsize=memsize, disk_free=disk_free))


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setattr(doctor.MACHINE_AUDIO, "runtime", str(tmp_path / "voice"))   # not this Mac's runtimes
    monkeypatch.setattr(doctor, "MACHINE_SOUND_RUNTIME", str(tmp_path / "sa"))
    r = tmp_path / "projects"
    (r / "films").mkdir(parents=True)
    (r / "stories").mkdir()
    return r


def test_machine_doctor_hides_film_rows_without_films(tools, root):
    from filmkit.modelsets import FILM_SET, STORY_SET
    rows = machine_rows(root)
    models = [k for k in rows if k.startswith("models:")]
    assert models == [f"models:{t}" for t in STORY_SET]
    assert not any(f"models:{t}" in rows for t in FILM_SET)


def test_machine_doctor_shows_them_with_a_film_project(tools, root):
    from filmkit.modelsets import FILM_SET, STORY_SET
    init_project(root / "films" / "f", "F", blank=True)
    rows = machine_rows(root)
    assert [k for k in rows if k.startswith("models:")] == [f"models:{t}" for t in (*STORY_SET, *FILM_SET)]


def test_memory_row_warns_below_32gb(tools, root):
    row = machine_rows(root, memsize=lambda: 16 * GIB)["memory"]
    assert row.group == "Machine" and row.status == "warn"
    assert "stories may be slow; films won't fit" in row.message and "16 GB" in row.message
    row = machine_rows(root, memsize=lambda: 36 * GIB)["memory"]
    assert row.status == "ok" and "36 GB" in row.message


def test_disk_row_warns_when_short(tools, root, tmp_path):
    from filmkit.modelsets import download_bytes
    seen = []
    need = download_bytes(None, tmp_path / "voice", tmp_path / "sa")        # the stories confirm's number too
    row = machine_rows(root, disk_free=lambda p: seen.append(p) or 5 * 10 ** 9)["disk"]
    assert row.group == "Machine" and row.status == "warn"
    assert "5.0 GB" in row.message and f"{need / 1e9:.1f} GB" in row.message
    assert row.fix
    assert seen == [Path.home()]                                   # no models folder: the home disk
    models = tmp_path / "models"
    models.mkdir()
    row = machine_rows(root, models_dir=str(models), disk_free=lambda p: seen.append(p) or need + 11 * GIB)["disk"]
    assert row.status == "ok" and seen[-1] == models


def test_machine_rows_are_only_on_the_machine_target(tools):
    rows = by_id(run_checks(target(), settings=(MachineSettings(), None), transport=transport(),
                            memsize=lambda: 8 * GIB, disk_free=lambda p: 0))
    assert "memory" not in rows and "disk" not in rows


def story_yaml(root, name, title, voice=None):
    import yaml
    d = root / "stories" / name
    d.mkdir(parents=True)
    data = {"title": title}
    if voice is not None:
        data["voice"] = voice
    (d / "story.yaml").write_text(yaml.safe_dump(data))


def test_voicestudio_row_skipped_when_nothing_uses_it(tools, root):
    story_yaml(root, "new", "New One", {"engine": "qwen3"})
    row = machine_rows(root)["voicestudio"]
    assert row.status == "skipped" and row.message == "no story or film uses VoiceStudio"
    assert machine_rows(None)["voicestudio"].message == "no story or film uses VoiceStudio"


def test_voicestudio_row_names_projects(tools, root):
    story_yaml(root, "lens", "The Lens That Saved Ships")             # made before qwen3: omnivoice
    row = machine_rows(root)["voicestudio"]
    assert row.status == "missing" and "used by The Lens That Saved Ships" in row.message
    assert row.fix == "Open the VoiceStudio app, then press Re-check."
    assert "CC-BY-NC" in row.note
    row = machine_rows(root, engines=GOOD_ENGINES)["voicestudio"]
    assert row.status == "ok" and "used by The Lens That Saved Ships" in row.message


def test_voicestudio_row_names_at_most_three(tools, root):
    for i in range(5):
        story_yaml(root, f"s{i}", f"Story {i}", {"engine": "voicestudio:omnivoice"})
    msg = machine_rows(root)["voicestudio"].message
    assert "used by Story 0, Story 1, Story 2 and 2 more" in msg


def test_voicestudio_row_counts_a_film_and_a_voice_override(tools, root):
    import yaml
    init_project(root / "films" / "f", "Film F", blank=True)
    vd = root / "films" / "f" / "bible" / "characters" / "mira" / "voice"
    vd.mkdir(parents=True)
    (vd / "voice.yaml").write_text(yaml.safe_dump({"engine": "voicestudio:omnivoice"}))
    assert "used by Film F" in machine_rows(root)["voicestudio"].message


def test_every_fix_is_a_plain_step(tools, root):
    story_yaml(root, "lens", "Lens")
    rows = machine_rows(root, memsize=lambda: 8 * GIB, disk_free=lambda p: 0)
    for r in rows.values():
        if r.fix:
            assert r.fix[0].isupper() and r.fix.endswith("."), (r.id, r.fix)
            assert ".yaml" not in r.fix and "uv run" not in r.fix


def test_disk_row_needs_the_film_models_too_when_films_are_wanted(tools, root, tmp_path):
    from filmkit.modelsets import download_bytes
    init_project(root / "films" / "f", "F", blank=True)
    need = download_bytes(None, tmp_path / "voice", tmp_path / "sa", films=True)
    assert f"{need / 1e9:.1f} GB" in machine_rows(root, disk_free=lambda p: 0)["disk"].message


def test_machine_target_never_raises(tools, root, monkeypatch):
    def boom(*a, **k):
        raise PermissionError("denied")
    monkeypatch.setattr(doctor, "films_wanted", boom)
    monkeypatch.setattr(doctor, "voicestudio_users", boom)
    rows = machine_rows(root)
    assert rows["projects"].status == "warn" and str(root) in rows["projects"].message
    assert rows["projects"].fix.endswith("press Re-check.")
    assert rows["voicestudio"].status == "skipped" and "models:qwen_edit_2511_lightning_2x" in rows


def gguf_missing_info():
    info = object_info(["qwen_edit_2509_lightning"], drop_node="UnetLoaderGGUF")
    info.pop("UnetLoaderGGUF", None)
    return info


def test_gguf_install_offered_when_the_pack_is_not_there(tools, tmp_path):
    base = tmp_path / "Documents" / "ComfyUI"
    (base / "custom_nodes").mkdir(parents=True)
    row = by_id(run_checks(target(), settings=(MachineSettings(models_dir=str(tmp_path)), None),
                           transport=transport(gguf_missing_info(), GOOD_ENGINES), home=tmp_path))["comfy-nodes"]
    assert row.action == "gguf-nodes" and row.action_args == {"dir": str(base)}
    assert row.fix == (f"Install ComfyUI-GGUF on Setup, or run: acs setup gguf-nodes --comfy {base}. "
                       "Then restart Comfy Desktop.")


def test_gguf_installed_but_not_loaded_says_restart(tools, tmp_path):
    base = tmp_path / "Documents" / "ComfyUI"
    (base / "custom_nodes" / "ComfyUI-GGUF").mkdir(parents=True)
    row = by_id(run_checks(target(), settings=(MachineSettings(models_dir=str(tmp_path)), None),
                           transport=transport(gguf_missing_info(), GOOD_ENGINES), home=tmp_path))["comfy-nodes"]
    assert row.status == "missing" and row.action is None and row.action_args == {}
    assert row.fix == "Restart Comfy Desktop to load ComfyUI-GGUF, then press Re-check."


def test_fix_texts_read_the_same_in_the_cli_and_on_home(tools, tmp_path):
    """No "above", "below" or "button": the same fix shows in `acs doctor` and on Home's first-run list."""
    stub(tools, "brew")
    runtime = tmp_path / "nowhere"
    rows = run_checks(target(voice_engine="qwen3", voice_runtime=str(runtime), sound_runtime=str(runtime)),
                      settings=(MachineSettings(), None), transport=transport(gguf_missing_info()), home=tmp_path)
    (tmp_path / "Documents" / "ComfyUI" / "custom_nodes").mkdir(parents=True)
    rows += run_checks(target(), settings=(MachineSettings(models_dir=str(tmp_path)), None),
                       transport=transport(gguf_missing_info(), GOOD_ENGINES), home=tmp_path)
    fixes = [r.fix for r in rows if r.fix]
    assert fixes
    for fix in fixes:
        assert not any(w in fix.lower() for w in ("above", "below", "button")), fix


def test_models_folder_row_offers_comfy_desktops_folder(tools, tmp_path):
    base = tmp_path / "Documents" / "ComfyUI"
    (base / "custom_nodes").mkdir(parents=True)
    (base / "models").mkdir()
    row = by_id(run_checks(target(), settings=(MachineSettings(), None), transport=transport(),
                           home=tmp_path))["models-folder"]
    assert (row.group, row.status) == ("Settings", "warn")
    assert row.action == "models-folder" and row.action_args == {"dir": str(base / "models")}
    assert row.fix == f"Use {base / 'models'} on Setup, or run: acs setup models-folder {base / 'models'}."


def test_models_folder_row_offers_the_newer_comfy_desktops_shared_folder(tools, tmp_path):
    shared = tmp_path / "ComfyUI-Shared" / "models"
    shared.mkdir(parents=True)
    cfg = tmp_path / "Library" / "Application Support" / "Comfy Desktop" / "instance-model-paths" / "inst-1.yaml"
    cfg.parent.mkdir(parents=True)
    cfg.write_text(f"comfy.desktop_0:\n  base_path: '{shared}'\n  is_default: true\n")
    argv = ["ComfyUI/main.py", "--extra-model-paths-config", str(cfg)]

    def handler(req):
        if req.url.path == "/system_stats":
            return httpx.Response(200, json={"system": {"argv": argv}})
        return httpx.Response(404)
    row = by_id(run_checks(target(), settings=(MachineSettings(), None), transport=httpx.MockTransport(handler),
                           home=tmp_path))["models-folder"]
    assert row.message == f"not set; Comfy Desktop's is {shared}"
    assert row.action == "models-folder" and row.action_args == {"dir": str(shared)}


def test_models_folder_row_without_comfy_desktop(tools, tmp_path):
    row = by_id(run_checks(target(), settings=(MachineSettings(), None), transport=transport(),
                           home=tmp_path))["models-folder"]
    assert row.status == "warn" and row.action is None
    assert row.fix == doctor.MODELS_FOLDER_FIX


def test_no_models_folder_row_once_it_is_set(tools, tmp_path):
    res = by_id(run_checks(target(), settings=(MachineSettings(models_dir=str(tmp_path)), None),
                           transport=transport(), home=tmp_path))
    assert "models-folder" not in res
