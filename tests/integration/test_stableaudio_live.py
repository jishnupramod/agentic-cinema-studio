import wave

import pytest

from filmkit.audio.sfx import SoundJob, StableAudioBackend

pytestmark = pytest.mark.stableaudio


def test_small_sfx_makes_a_short_effect(tmp_path):
    be = StableAudioBackend("~/stable-audio-3")
    assert be.check() == []
    out = be.generate(SoundJob("a single wooden door knock", 3, 11, tmp_path / "knock.wav"))
    with wave.open(str(out)) as w:
        assert w.getnchannels() == 2 and w.getframerate() == 44100 and w.getnframes() > 2 * 44100
