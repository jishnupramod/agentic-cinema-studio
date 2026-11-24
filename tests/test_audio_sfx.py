from __future__ import annotations

import subprocess
import wave
from pathlib import Path

import pytest

from filmkit.audio.sfx import LICENCE_URL, FakeSoundBackend, SoundBackendDown, SoundJob, StableAudioBackend
from filmkit.backends import BackendError


def _runtime(tmp_path: Path) -> Path:
    exe = tmp_path / "rt/.venv/bin/stable-audio"
    exe.parent.mkdir(parents=True)
    exe.write_text("#!/bin/sh\n")
    exe.chmod(0o755)
    return tmp_path / "rt"


def test_check_reports_a_missing_runtime(tmp_path):
    problems = StableAudioBackend(tmp_path / "nowhere").check()
    assert len(problems) == 1 and "no Stable Audio runtime" in problems[0]
    assert "install it on Setup or run acs setup stable-audio, or set `sound: {enabled: false}` in story.yaml" in problems[0]
    assert StableAudioBackend(_runtime(tmp_path)).check() == []


def test_runtime_path_expands_the_home_folder():
    assert StableAudioBackend("~/stable-audio-3").runtime == Path.home() / "stable-audio-3"


def test_generate_runs_the_cli_and_renames_the_output(tmp_path, monkeypatch):
    rt, seen = _runtime(tmp_path), {}

    def fake_run(argv, **kw):
        seen.update(argv=argv, **kw)
        Path(argv[argv.index("-o") + 1]).write_bytes(b"RIFF")
        return subprocess.CompletedProcess(argv, 0, "Saved", "")

    monkeypatch.setattr(subprocess, "run", fake_run)
    out = tmp_path / "s/x001.wav"
    got = StableAudioBackend(rt, timeout_s=9).generate(SoundJob("wind over dust", 12.5, 7, out))
    assert got == out and out.read_bytes() == b"RIFF"
    argv = seen["argv"]
    assert argv[0] == str(rt / ".venv/bin/stable-audio")
    assert argv[1:9] == ["--model", "small-sfx", "-p", "wind over dust", "--duration", "12.5", "--seed", "7"]
    assert argv[9] == "-o" and argv[10] != str(out)               # written to a temporary name first
    assert seen["stdin"] is subprocess.DEVNULL and seen["cwd"] == rt and seen["timeout"] == 9
    assert not list(out.parent.glob("*.part*"))


def test_gated_model_names_the_licence(tmp_path, monkeypatch):
    from filmkit.settings import config_dir
    marker = config_dir() / "hf-access.yaml"
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text("repo: stabilityai/stable-audio-3-small-sfx\nok_at: x\n")
    monkeypatch.setattr(subprocess, "run", lambda argv, **kw: subprocess.CompletedProcess(
        argv, 1, "", "huggingface_hub.errors.GatedRepoError: 403 ... is restricted"))
    with pytest.raises(SoundBackendDown, match="accept") as e:
        StableAudioBackend(_runtime(tmp_path)).generate(SoundJob("x", 2, 1, tmp_path / "o.wav"))
    assert LICENCE_URL in str(e.value) and "acs setup huggingface" in str(e.value)
    assert not marker.exists()          # the next run skips sound until access is checked again


def test_failure_and_timeout_are_backend_errors(tmp_path, monkeypatch):
    rt = _runtime(tmp_path)
    monkeypatch.setattr(subprocess, "run", lambda argv, **kw: subprocess.CompletedProcess(argv, 2, "", "boom\nbad"))
    with pytest.raises(BackendError, match=r"exit 2.*bad") as e:
        StableAudioBackend(rt).generate(SoundJob("x", 2, 1, tmp_path / "o.wav"))
    assert not isinstance(e.value, SoundBackendDown)                  # one bad take is not a dead backend

    def slow(argv, **kw):
        raise subprocess.TimeoutExpired(argv, kw["timeout"])

    monkeypatch.setattr(subprocess, "run", slow)
    with pytest.raises(SoundBackendDown, match="longer than 5 s"):
        StableAudioBackend(rt, timeout_s=5).generate(SoundJob("x", 2, 1, tmp_path / "o.wav"))
    assert not list(tmp_path.glob("*.part*"))


def test_an_unrunnable_executable_is_a_dead_backend(tmp_path, monkeypatch):
    def broken(argv, **kw):
        raise PermissionError("not executable")

    monkeypatch.setattr(subprocess, "run", broken)
    with pytest.raises(SoundBackendDown, match="cannot run"):
        StableAudioBackend(_runtime(tmp_path)).generate(SoundJob("x", 2, 1, tmp_path / "o.wav"))


def test_a_good_take_is_kept_even_if_the_log_mentions_a_restriction(tmp_path, monkeypatch):
    def fake_run(argv, **kw):
        Path(argv[argv.index("-o") + 1]).write_bytes(b"RIFF")
        return subprocess.CompletedProcess(argv, 0, "", "warning: the prompt filter is restricted; GatedRepoError seen")

    monkeypatch.setattr(subprocess, "run", fake_run)
    out = tmp_path / "o.wav"
    assert StableAudioBackend(_runtime(tmp_path)).generate(SoundJob("x", 2, 1, out)) == out
    assert out.read_bytes() == b"RIFF"


def test_missing_runtime_fails_before_running(tmp_path, monkeypatch):
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("must not run"))
    with pytest.raises(SoundBackendDown, match="no Stable Audio runtime"):
        StableAudioBackend(tmp_path / "none").generate(SoundJob("x", 2, 1, tmp_path / "o.wav"))


def test_fake_backend_writes_stereo_44k_with_a_silent_tail(tmp_path):
    be = FakeSoundBackend(fail_stems={"x002"})
    out = be.generate(SoundJob("rain", 3.0, 5, tmp_path / "x001.wav"))
    with wave.open(str(out)) as w:
        assert (w.getnchannels(), w.getframerate(), w.getnframes()) == (2, 44100, 3 * 44100)
        frames = w.readframes(w.getnframes())
    assert frames[-4 * 100:] == b"\x00" * 400 and any(frames[:4000])
    assert be.jobs[0].prompt == "rain"
    with pytest.raises(BackendError):
        be.generate(SoundJob("rain", 1.0, 5, tmp_path / "x002.wav"))


def test_missing_runtime_names_the_config_file(tmp_path):
    from filmkit.audio.sfx import StableAudioBackend
    assert "story.yaml" in StableAudioBackend(tmp_path / "nope").check()[0]
    assert "film.yaml" in StableAudioBackend(tmp_path / "nope", config_file="film.yaml").check()[0]
