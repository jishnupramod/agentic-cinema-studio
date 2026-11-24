import pytest

from filmkit.audio.engines import DEFAULT_RUNTIME
from filmkit.audio.qwen3 import Qwen3Backend, runtime_python

pytestmark = pytest.mark.qwen3voice

FIRST = "Hello from the voice runtime."
SECOND = "Hello again from the voice runtime."


def _check_wav(path):
    data = path.read_bytes()
    assert data[:4] == b"RIFF"
    return data


def test_design_clone_and_transcribe(tmp_path):
    if not runtime_python(DEFAULT_RUNTIME).is_file():
        pytest.skip(f"no voice runtime at {DEFAULT_RUNTIME} — run `acs setup voice`")
    be = Qwen3Backend(DEFAULT_RUNTIME, timeout_s=300)
    try:
        be.check("qwen3")
        designed = be.synthesize(FIRST, engine="qwen3", seed=1, language="en", effect_preset="none",
                                 instruct="A calm male narrator.")
        first = tmp_path / "first.wav"
        first.write_bytes(designed.wav)
        _check_wav(first)
        assert designed.duration > 0.5

        cloned = be.synthesize(SECOND, engine="qwen3", seed=1, language="en", effect_preset="none",
                               ref_audio=first, ref_text=FIRST)
        second = tmp_path / "second.wav"
        second.write_bytes(cloned.wav)
        _check_wav(second)
        assert cloned.duration > 0.5

        assert "voice runtime" in be.transcribe(first, "en").lower()
        assert "voice runtime" in be.transcribe(second, "en").lower()
    finally:
        be.close()
