import sys
from pathlib import Path

import pytest

from filmkit.audio.backend import VoiceError
from filmkit.audio.qwen3 import Qwen3Backend, runtime_python, worker_path
from filmkit.media import probe_audio

FAKE = str(Path(__file__).with_name("fake_voice_worker.py"))


def backend(tmp_path, *flags, timeout=5):
    b = Qwen3Backend(tmp_path / "rt", timeout_s=timeout,
                     argv=[sys.executable, FAKE, "--state", str(tmp_path / "n"), *flags])
    return b


def test_paths():
    assert worker_path().name == "voice_worker.py" and worker_path().is_file()
    assert runtime_python("~/rt") == Path("~/rt").expanduser() / ".venv" / "bin" / "python"


def test_missing_runtime_is_fatal_with_the_fix(tmp_path):
    with pytest.raises(VoiceError) as e:
        Qwen3Backend(tmp_path / "nowhere", timeout_s=5).check("qwen3")
    assert e.value.fatal and "acs setup voice" in e.value.message


def test_check_pings(tmp_path):
    b = backend(tmp_path)
    b.check("qwen3")
    b.close()


def test_describe_passes_the_whole_description(tmp_path):
    assert backend(tmp_path).describe("  A dry voice. Slow, with pauses.  ") == ("A dry voice. Slow, with pauses.", [])


def test_design_then_clone(tmp_path):
    b = backend(tmp_path)
    s = b.synthesize("Hi.", engine="qwen3", seed=7, language="en", effect_preset="raw", instruct="deep")
    assert s.wav.startswith(b"RIFF") and s.seed == 7 and s.duration == 1.0 and s.dropped is False
    ref = tmp_path / "ref.wav"
    ref.write_bytes(s.wav)
    c = b.synthesize("Again.", engine="qwen3", seed=None, language="en", effect_preset="raw",
                     instruct="ignored", ref_audio=ref, ref_text="Hi.")
    assert c.seed == 42
    assert b.transcribe(ref, "en") == "heard ref.wav"
    b.close()


def test_design_without_instruct_is_refused(tmp_path):
    with pytest.raises(VoiceError) as e:
        backend(tmp_path).synthesize("Hi.", engine="qwen3", seed=1, language="en", effect_preset="raw")
    assert e.value.fatal


def test_noise_on_stdout_is_skipped(tmp_path):
    b = backend(tmp_path, "--noise")
    assert b.transcribe(tmp_path / "x.wav", "en") == "heard x.wav"
    b.close()


def test_errors_map_to_voice_errors(tmp_path):
    with pytest.raises(VoiceError) as e:
        backend(tmp_path, "--fail", "design").synthesize("Hi.", engine="qwen3", seed=1, language="en",
                                                         effect_preset="raw", instruct="x")
    assert not e.value.fatal and "design went wrong" in e.value.message
    with pytest.raises(VoiceError) as e:
        backend(tmp_path, "--fatal", "transcribe").transcribe(tmp_path / "x.wav", "en")
    assert e.value.fatal


def test_a_crash_restarts_once(tmp_path):
    b = backend(tmp_path, "--die-after", "2")
    b.transcribe(tmp_path / "a.wav", "en")              # request 1
    assert b.transcribe(tmp_path / "b.wav", "en") == "heard b.wav"   # 2 crashes, restart answers it as 3
    b.close()


def test_two_failures_are_fatal_with_the_stderr_tail(tmp_path):
    b = backend(tmp_path, "--die")                      # every worker dies on its first request
    with pytest.raises(VoiceError) as e:
        b.transcribe(tmp_path / "a.wav", "en")
    assert e.value.fatal and "worker crashed" in e.value.message
    b.close()


def test_hang_times_out_restarts_then_is_fatal(tmp_path):
    b = Qwen3Backend(tmp_path / "rt", timeout_s=1, argv=[sys.executable, FAKE, "--hang-on", "transcribe"])
    with pytest.raises(VoiceError) as e:
        b.transcribe(tmp_path / "a.wav", "en")
    assert e.value.fatal and "stopped responding" in e.value.message
    b.close()


def test_duration_target_speeds_long_audio_up(tmp_path):
    b = backend(tmp_path, "--seconds", "2.0")
    s = b.synthesize("Hi.", engine="qwen3", seed=1, language="en", effect_preset="raw", instruct="x", duration=1.6)
    out = tmp_path / "s.wav"
    out.write_bytes(s.wav)
    assert abs(probe_audio(out) - 1.6) < 0.05 and abs(s.duration - 1.6) < 0.05
    short = b.synthesize("Hi.", engine="qwen3", seed=1, language="en", effect_preset="raw", instruct="x",
                         duration=3.0)
    assert short.duration == 2.0
    b.close()


def test_close_stops_the_worker_and_removes_the_temp_dir(tmp_path):
    b = backend(tmp_path)
    b.synthesize("Hi.", engine="qwen3", seed=1, language="en", effect_preset="raw", instruct="x")
    proc, workdir = b._proc, b._dir
    b.close()
    assert proc.poll() is not None and not workdir.exists()
    b.close()                                           # a second close is harmless
