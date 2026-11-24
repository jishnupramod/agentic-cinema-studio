import os
from pathlib import Path

import pytest

from filmkit import setup
from filmkit.comfy.templates import BUILTIN_DIR, load_template
from filmkit.setup import SetupError, download_models, install_ffmpeg, install_stable_audio, install_voice_runtime, missing_files, wanted_files

T = "qwen_edit_2511_lightning_2x"


def command_key(argv):
    """'git clone' / 'git fetch' / 'git checkout' (also for `git -C DIR <verb>`), else the program name."""
    if argv[0] != "git":
        return argv[0]
    return f"git {argv[3] if argv[1] == '-C' else argv[1]}"


class Recorder:
    """A fake `run`: records (argv, cwd) and returns the exit code configured for that command (default 0)."""
    def __init__(self, codes=None):
        self.calls, self.codes = [], dict(codes or {})

    def __call__(self, argv, cwd=None):
        self.calls.append((argv, cwd))
        return self.codes.get(command_key(argv), 0)


def which_all(name):
    return f"/usr/bin/{name}"


def fake_download(written):
    def download(repo, path, staging):
        f = Path(staging) / path
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(b"model")
        written.append((repo, path))
        return f
    return download


def test_wanted_files_dedupes_shared_files():
    files = wanted_files(["wan22_i2v_14b_lightning", "wan22_flf_14b_lightning"], [BUILTIN_DIR])
    keys = [(f.folder, f.file) for f in files]
    assert len(keys) == len(set(keys)) == 6
    assert all(f.repo and f.path and f.bytes > 0 for f in files)


def test_wanted_files_unknown_template():
    with pytest.raises(SetupError, match="nope"):
        wanted_files(["nope"], [BUILTIN_DIR])


def test_download_only_missing_then_move(tmp_path):
    models = tmp_path / "models"
    t = load_template(T, [BUILTIN_DIR])
    have = t.requires_models[0]
    (models / have["folder"]).mkdir(parents=True)
    (models / have["folder"] / have["file"]).write_bytes(b"x")
    written, lines = [], []
    got = download_models([T], models, [BUILTIN_DIR], log=lines.append, download=fake_download(written),
                          disk_free=lambda d: 10**13)
    assert len(got) == len(t.requires_models) - 1 == len(written)
    for m in t.requires_models:
        assert (models / m["folder"] / m["file"]).is_file()
    assert lines[0].startswith(f"fetching 1/{len(got)} ") and "GB)" in lines[0]
    assert any(l.startswith("fetched ") for l in lines)
    assert missing_files(wanted_files([T], [BUILTIN_DIR]), models) == []


def test_nothing_missing(tmp_path):
    models = tmp_path / "models"
    for m in load_template(T, [BUILTIN_DIR]).requires_models:
        (models / m["folder"]).mkdir(parents=True, exist_ok=True)
        (models / m["folder"] / m["file"]).write_bytes(b"x")
    lines = []
    assert download_models([T], models, [BUILTIN_DIR], log=lines.append, download=None, disk_free=lambda d: 0) == []
    assert lines == ["all model files are present"]


def test_disk_space_refusal(tmp_path):
    with pytest.raises(SetupError, match=r"needs .* GB plus 2 GB to spare; 1.0 GB free in"):
        download_models([T], tmp_path, [BUILTIN_DIR], log=print, download=fake_download([]),
                        disk_free=lambda d: 10**9)


def test_failure_midway_leaves_no_partial_file_and_a_rerun_works(tmp_path):
    models = tmp_path / "models"
    models.mkdir()
    calls = []

    def flaky(repo, path, staging):
        calls.append(path)
        f = Path(staging) / path
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(b"half")                      # a leftover in staging
        if len(calls) == 2:
            raise ConnectionError("network down")
        return f

    with pytest.raises(SetupError, match="download failed for .*: network down"):
        download_models([T], models, [BUILTIN_DIR], log=lambda s: None, download=flaky, disk_free=lambda d: 10**13)
    t = load_template(T, [BUILTIN_DIR])
    second = t.requires_models[1]
    assert not (models / second["folder"] / second["file"]).exists()
    download_models([T], models, [BUILTIN_DIR], log=lambda s: None, download=fake_download([]),
                    disk_free=lambda d: 10**13)
    assert all((models / m["folder"] / m["file"]).is_file() for m in t.requires_models)


def test_hugging_face_refusal_text(tmp_path):
    class GatedRepoError(Exception):
        pass

    def refuse(repo, path, staging):
        raise GatedRepoError("401 gated")

    with pytest.raises(SetupError, match=r"Hugging Face refused .* hf auth login"):
        download_models([T], tmp_path, [BUILTIN_DIR], log=lambda s: None, download=refuse, disk_free=lambda d: 10**13)


def test_missing_source_fails_up_front(tmp_path):
    wf = tmp_path / "wf"
    wf.mkdir()
    (wf / "mine.json").write_text("{}")
    (wf / "mine.manifest.yaml").write_text(
        "kind: image\nworkflow: mine.json\nrequires:\n  models:\n"
        "    - {node: X, input: y, file: mine.safetensors, folder: checkpoints}\n")
    with pytest.raises(SetupError, match="no download source for checkpoints/mine.safetensors"):
        download_models(["mine"], tmp_path / "m", [wf, BUILTIN_DIR], log=lambda s: None, download=fake_download([]),
                        disk_free=lambda d: 10**13)


def test_fake_mode_download(tmp_path, monkeypatch):
    monkeypatch.setenv("FILMKIT_FAKE_SETUP", "1")
    got = download_models([T], tmp_path, [BUILTIN_DIR], log=lambda s: None, disk_free=lambda d: 10**13)
    assert got and all((tmp_path / f.folder / f.file).is_file() for f in got)


def test_stable_audio_steps(tmp_path):
    run, lines = Recorder(), []
    install_stable_audio(tmp_path / "sa", log=lines.append, run=run, which=which_all)
    argvs = [c[0] for c in run.calls]
    assert argvs[0] == ["git", "clone", setup.REPO_URL, str(tmp_path / "sa")]
    assert argvs[1] == ["git", "-C", str(tmp_path / "sa"), "fetch", "--quiet", "origin", setup.COMMIT]
    assert argvs[2] == ["git", "-C", str(tmp_path / "sa"), "checkout", "--quiet", setup.COMMIT]
    assert run.calls[3] == (["uv", "sync"], tmp_path / "sa")
    assert any("huggingface.co" in l for l in lines)


def test_stable_audio_skips_clone_when_present_and_ignores_fetch_failure(tmp_path):
    (tmp_path / "sa" / ".git").mkdir(parents=True)
    run = Recorder({"git fetch": 1})
    install_stable_audio(tmp_path / "sa", log=lambda s: None, run=run, which=which_all)
    assert [c[0][3] if c[0][0] == "git" else c[0][0] for c in run.calls] == ["fetch", "checkout", "uv"]


@pytest.mark.parametrize("absent,msg", [("git", "git is needed"), ("uv", "uv is needed: https://docs.astral.sh/uv/")])
def test_stable_audio_needs_git_and_uv(tmp_path, absent, msg):
    with pytest.raises(SetupError, match=msg):
        install_stable_audio(tmp_path / "sa", log=lambda s: None, run=Recorder(),
                             which=lambda n: None if n == absent else which_all(n))


def test_stable_audio_uv_failure(tmp_path):
    with pytest.raises(SetupError, match="uv sync failed"):
        install_stable_audio(tmp_path / "sa", log=lambda s: None, run=Recorder({"uv": 1}), which=which_all)


def test_stable_audio_fake_mode(tmp_path, monkeypatch):
    monkeypatch.setenv("FILMKIT_FAKE_SETUP", "1")
    install_stable_audio(tmp_path / "sa", log=lambda s: None)
    exe = tmp_path / "sa" / ".venv" / "bin" / "stable-audio"
    assert exe.is_file() and os.access(exe, os.X_OK)


def test_ffmpeg(monkeypatch):
    run = Recorder()
    install_ffmpeg(log=lambda s: None, run=run, which=which_all)
    assert run.calls == [(["brew", "install", "ffmpeg"], None)]
    with pytest.raises(SetupError, match="Homebrew isn't installed — install ffmpeg from https://ffmpeg.org"):
        install_ffmpeg(log=lambda s: None, run=Recorder(), which=lambda n: None)
    with pytest.raises(SetupError, match="brew install ffmpeg failed"):
        install_ffmpeg(log=lambda s: None, run=Recorder({"brew": 1}), which=which_all)
    monkeypatch.setenv("FILMKIT_FAKE_SETUP", "1")
    lines = []
    install_ffmpeg(log=lines.append)
    assert lines == ["brew install ffmpeg (fake)"]


def test_move_across_disks_uses_part_file(tmp_path, monkeypatch):
    import errno
    real = os.replace
    n = {"i": 0}

    def replace(a, b):
        n["i"] += 1
        if n["i"] == 1:
            raise OSError(errno.EXDEV, "cross-device")
        return real(a, b)

    monkeypatch.setattr(setup.os, "replace", replace)
    models = tmp_path / "models"
    got = download_models([T], models, [BUILTIN_DIR], log=lambda s: None, download=fake_download([]),
                          disk_free=lambda d: 10**13)
    assert got and all((models / f.folder / f.file).is_file() for f in got)
    assert not list(models.rglob("*.part"))


def test_move_failure_is_a_setup_error(tmp_path, monkeypatch):
    import errno

    def replace(a, b):
        raise OSError(errno.EACCES, "denied")

    monkeypatch.setattr(setup.os, "replace", replace)
    models = tmp_path / "models"
    with pytest.raises(SetupError, match="can't write to .*denied"):
        download_models([T], models, [BUILTIN_DIR], log=lambda s: None, download=fake_download([]),
                        disk_free=lambda d: 10**13)
    assert not [p for p in models.rglob("*") if p.is_file() and p.parent.name != ".filmkit_downloads"
                and "filmkit_downloads" not in p.parts]


def test_install_voice_runtime_runs_uv_then_downloads(tmp_path):
    calls = []
    install_voice_runtime(tmp_path / "rt", log=lambda s: None, run=lambda argv, cwd=None: calls.append(argv) or 0,
                          which=lambda n: "/usr/bin/" + n)
    assert calls[0][:2] == ["uv", "venv"] and "3.12" in calls[0] and "--allow-existing" in calls[0]
    assert calls[1][:3] == ["uv", "pip", "install"] and "mlx-audio==0.5.8" in calls[1] and "mlx-whisper==0.4.3" in calls[1]
    assert "soundfile==0.14.0" in calls[1]
    assert calls[2][-1] == "--download" and calls[2][-2].endswith("voice_worker.py")


def test_install_voice_runtime_needs_uv(tmp_path):
    with pytest.raises(SetupError, match="uv is needed"):
        install_voice_runtime(tmp_path, log=lambda s: None, run=lambda *a, **k: 0, which=lambda n: None)


def test_install_voice_runtime_reports_a_failed_download(tmp_path):
    codes = iter([0, 0, 1])
    with pytest.raises(SetupError, match="downloading the voice models failed"):
        install_voice_runtime(tmp_path, log=lambda s: None, run=lambda *a, **k: next(codes),
                              which=lambda n: "/usr/bin/" + n)


@pytest.mark.parametrize("fail_at,msg", [(0, "uv venv failed"), (1, "installing mlx-audio")])
def test_install_voice_runtime_reports_failed_steps(tmp_path, fail_at, msg):
    codes = iter([1 if i == fail_at else 0 for i in range(3)])
    with pytest.raises(SetupError, match=msg):
        install_voice_runtime(tmp_path, log=lambda s: None, run=lambda *a, **k: next(codes),
                              which=lambda n: "/usr/bin/" + n)


def test_fake_voice_runtime(tmp_path, monkeypatch):
    monkeypatch.setenv("FILMKIT_FAKE_SETUP", "1")
    install_voice_runtime(tmp_path / "rt", log=lambda s: None)
    assert (tmp_path / "rt" / ".venv" / "bin" / "python").is_file()


def _fake_env(monkeypatch):
    monkeypatch.setenv("ACS_FAKE_SETUP", "1")


@pytest.mark.parametrize("install,rel", [(install_stable_audio, ".venv/bin/stable-audio"),
                                         (install_voice_runtime, ".venv/bin/python")])
def test_fake_install_leaves_a_symlink_target_alone(tmp_path, monkeypatch, install, rel):
    _fake_env(monkeypatch)
    target = tmp_path / "real.txt"
    target.write_text("keep me")
    exe = tmp_path / "rt" / rel
    exe.parent.mkdir(parents=True)
    exe.symlink_to(target)
    install(tmp_path / "rt", log=lambda s: None)
    assert target.read_text() == "keep me" and exe.is_symlink()


@pytest.mark.parametrize("install,rel", [(install_stable_audio, ".venv/bin/stable-audio"),
                                         (install_voice_runtime, ".venv/bin/python")])
def test_fake_install_leaves_a_dangling_symlink_and_an_existing_file_alone(tmp_path, monkeypatch, install, rel):
    _fake_env(monkeypatch)
    exe = tmp_path / "rt" / rel
    exe.parent.mkdir(parents=True)
    exe.symlink_to(tmp_path / "nowhere")
    install(tmp_path / "rt", log=lambda s: None)
    assert exe.is_symlink() and not (tmp_path / "nowhere").exists()
    exe.unlink()
    exe.write_text("real binary")
    install(tmp_path / "rt", log=lambda s: None)
    assert exe.read_text() == "real binary"


@pytest.mark.parametrize("install,rel", [(install_stable_audio, ".venv/bin/stable-audio"),
                                         (install_voice_runtime, ".venv/bin/python")])
def test_fake_install_creates_a_stub_where_nothing_is_and_runs_no_tools(tmp_path, monkeypatch, install, rel):
    _fake_env(monkeypatch)
    ran = []
    install(tmp_path / "rt", log=lambda s: None, run=lambda *a, **k: ran.append(a) or 0,
            which=lambda n: ran.append(n))
    exe = tmp_path / "rt" / rel
    assert exe.read_text() == "#!/bin/sh\nexit 0\n" and os.access(exe, os.X_OK) and not ran
