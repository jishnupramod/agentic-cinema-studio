import os
import tempfile
from pathlib import Path

import pytest
import yaml
from PIL import Image


REAL_HOME = os.environ.get("HOME", "")   # for the few read-only lookups that need it (uv's Python installs)


def pytest_configure(config):
    """CLI tests assert on plain text; a terminal that forces colour (e.g. FORCE_COLOR=3 in Ghostty) would
    make rich write ANSI codes into captured output. The CLIs build their consoles at import time, so the
    variables are cleared before any test module is collected."""
    for var in [v for v in os.environ if v.startswith(("ACS_", "FILMKIT_", "STORYKIT_"))]:
        os.environ.pop(var, None)
    # GITHUB_ACTIONS and PY_COLORS make Typer force a terminal (ANSI help) on CI.
    for var in ("FORCE_COLOR", "CLICOLOR_FORCE", "TTY_COMPATIBLE", "TTY_INTERACTIVE", "GITHUB_ACTIONS", "PY_COLORS"):
        os.environ.pop(var, None)
    # Wide enough that rich never folds a long temp path mid-name (where it folds depends on the path's length).
    os.environ["COLUMNS"] = "400"
    # Before collection and module-scoped fixtures, so not even those see the real home; each test then gets a
    # fresh one of its own (_home_in_tmp).
    os.environ["HOME"] = tempfile.mkdtemp(prefix="acs-test-home-")


def _png(path: Path, color=(200, 80, 80)):
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (64, 64), color).save(path)


def build_project(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "film.yaml").write_text(yaml.safe_dump({
        "title": "Test Film", "fps": 16, "width": 320, "height": 192,
        "keyframe_template": "fake_image", "video_template": "fake_video",
    }))
    (root / "script.md").write_text("# Test\n")
    style = root / "bible/style"
    style.mkdir(parents=True)
    (style / "style.yaml").write_text(yaml.safe_dump({
        "preamble": "flat 2D animation, bold outlines",
        "negative": "photo, blurry", "reminder": "2D animation"}))
    _png(style / "style1.png", (10, 10, 200))
    for cid, tok in [("mira", "Mira, girl with red scarf"), ("tom", "Tom, tall boy in green coat")]:
        d = root / "bible/characters" / cid
        d.mkdir(parents=True)
        (d / "character.yaml").write_text(yaml.safe_dump({"name": cid.title(), "tokens": tok}))
        _png(d / "refs/a_sheet.png")
        _png(d / "refs/b_side.png")
    loc = root / "bible/locations/lighthouse"
    loc.mkdir(parents=True)
    (loc / "location.yaml").write_text(yaml.safe_dump({"name": "Lighthouse", "tokens": "inside a stone lighthouse"}))
    _png(loc / "refs/wide.png", (90, 90, 90))
    (root / "shots.yaml").write_text(yaml.safe_dump([
        {"id": "s01_sh01", "scene": "s01", "duration": 1, "characters": ["mira"],
         "location": "lighthouse", "action": "Mira looks out of the window", "camera": "wide shot"},
        {"id": "s01_sh02", "scene": "s01", "duration": 1, "characters": ["mira", "tom"],
         "action": "Tom enters and waves", "camera": "medium shot, slow pan"},
        {"id": "s02_sh01", "scene": "s02", "duration": 1, "characters": ["tom"],
         "action": "Tom keeps walking", "start_from": "previous_shot"},
    ], sort_keys=False))
    return root


@pytest.fixture
def make_project(tmp_path):
    return lambda name="film": build_project(tmp_path / name)


def approve_videos(root: Path, shot_ids=None):
    """Generate and approve fake keyframes and videos for `shot_ids` (default: every shot); returns the reloaded
    Project. Each fake clip is 17 frames at 16 fps."""
    from filmkit.backends.fake import FakeBackend
    from filmkit.pipeline import run_keyframes, run_videos
    from filmkit.project import Project
    from filmkit.state import approve
    p, b, q = Project.load(root), FakeBackend(), (lambda *a: None)
    wanted = set(shot_ids or [s.id for s in p.shots])
    for _ in range(2):
        run_keyframes(p, b, [s for s in wanted if not p.shot(s).approved.keyframe] or None, log=q)
        for s in wanted:
            ks = [t for t in p.list_takes(s, "keyframe") if t.outcome == "ok"]
            if ks and not p.shot(s).approved.keyframe:
                approve(p, s, ks[0].take_id)
        run_videos(p, b, [s for s in wanted if p.shot(s).approved.keyframe and not p.shot(s).approved.video]
                   or None, log=q)
        for s in wanted:
            vs = [t for t in p.list_takes(s, "video") if t.outcome == "ok"]
            if vs and not p.shot(s).approved.video:
                approve(p, s, vs[0].take_id)
    return Project.load(root)


@pytest.fixture(autouse=True)
def _machine_settings_in_tmp(tmp_path_factory, monkeypatch):
    """No test ever reads or writes the real ~/.config/acs or ~/.config/filmkit, even from a shell that exports one
    of the config-dir names: ACS_CONFIG_DIR (read first) points at a temp folder and the old names are dropped."""
    for name in ("FILMKIT_CONFIG_DIR", "STORYKIT_CONFIG_DIR"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("ACS_CONFIG_DIR", str(tmp_path_factory.mktemp("acs-config")))



_REAL = {}


@pytest.fixture(autouse=True)
def _hugging_face_in_tmp(tmp_path_factory, monkeypatch):
    """No test reads or writes the real Hugging Face token or cache, and none reaches huggingface.co. Stable Audio
    counts as ready (installed and signed in) unless a test asks for `real_sound_ready` or patches it itself."""
    import huggingface_hub
    from huggingface_hub import constants

    from filmkit import hf
    home = tmp_path_factory.mktemp("hf-home")
    monkeypatch.setattr(constants, "HF_TOKEN_PATH", str(home / "token"))
    monkeypatch.setattr(constants, "HF_STORED_TOKENS_PATH", str(home / "stored_tokens"))
    monkeypatch.setattr(constants, "HF_HUB_CACHE", str(home / "hub"))
    for var in ("HF_TOKEN", "HUGGING_FACE_HUB_TOKEN", "HF_OIDC_RESOURCE"):
        monkeypatch.delenv(var, raising=False)

    def no_network(*a, **k):
        raise AssertionError("a test tried to reach huggingface.co")

    monkeypatch.setattr(huggingface_hub, "auth_check", no_network)
    monkeypatch.setattr(huggingface_hub, "login", no_network)
    _REAL.setdefault("sound_ready", hf.sound_ready)
    monkeypatch.setattr(hf, "sound_ready", lambda runtime: None)


@pytest.fixture
def real_sound_ready(monkeypatch):
    """Undo the conftest's always-ready `sound_ready` for this test."""
    from filmkit import hf
    monkeypatch.setattr(hf, "sound_ready", _REAL["sound_ready"])
    return _REAL["sound_ready"]


@pytest.fixture(autouse=True)
def _machine_runtimes_in_tmp(tmp_path_factory, monkeypatch):
    """The machine default runtimes (Stable Audio, Qwen3 voice) point at temp folders, never the real home, and
    HF_HOME is a temp folder unless the run already set one. Tests that pin their own values patch after this."""
    from filmkit import doctor
    base = tmp_path_factory.mktemp("machine-runtimes")
    monkeypatch.setattr(doctor.MACHINE_AUDIO, "runtime", str(base / "qwen3-voice"), raising=False)
    monkeypatch.setattr(doctor, "MACHINE_SOUND_RUNTIME", str(base / "stable-audio-3"))
    if not os.environ.get("HF_HOME"):
        monkeypatch.setenv("HF_HOME", str(base / "hf"))


@pytest.fixture(autouse=True)
def _home_in_tmp(tmp_path_factory, monkeypatch):
    """No test sees the real home folder: Path.home() and ~ are a temp folder, so nothing finds (or writes into)
    the machine's real Comfy Desktop, runtimes or caches. A test that needs a home of its own sets HOME itself;
    a read-only lookup that needs the real one (uv's Python installs) passes REAL_HOME explicitly."""
    monkeypatch.setenv("HOME", str(tmp_path_factory.mktemp("home")))


@pytest.fixture(autouse=True)
def _disk_has_room(monkeypatch):
    """Setup checks free space before downloading; no test depends on how full the real disk is. Tests of the
    low-space path pass their own `disk_free`."""
    from filmkit import setup
    _REAL.setdefault("free_space", setup.free_space)
    monkeypatch.setattr(setup, "free_space", lambda path: 10 ** 13)
