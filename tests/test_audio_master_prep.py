import subprocess
import wave

import pytest

from filmkit.audio import master, prep


def _tone(path, seconds=2.0, rate=48000):
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                    f"sine=frequency=440:duration={seconds}", "-ar", str(rate), "-ac", "1", str(path)], check=True)
    return path


def test_master_and_prep_live_in_filmkit(tmp_path):
    a = _tone(tmp_path / "a.wav", 0.5)
    master.place_audio([(0.25, a)], 1.0, tmp_path / "o.wav", tmp_path / "w")
    with wave.open(str(tmp_path / "o.wav")) as w:
        assert w.getframerate() == master.RATE and w.getnframes() == master.RATE
    m = master.measure_loudness(_tone(tmp_path / "t.wav"))
    assert m is not None and m["input_i"] < -3
    prep.level_effect(tmp_path / "t.wav", tmp_path / "fx.wav", lufs=-28)
    assert prep.duration_of(tmp_path / "fx.wav") == pytest.approx(2.0, abs=0.01)


def test_storykit_reuses_the_same_objects():
    from storykit.music import prep as sk_prep
    from storykit.render import encode
    assert encode.loudnorm is master.loudnorm and encode._ffmpeg is master._ffmpeg and encode.RATE == master.RATE
    assert sk_prep.level_bed is prep.level_bed and sk_prep.loop_to is prep.loop_to


def test_ffmpeg_timeout_is_a_plain_error(monkeypatch):
    def hang(cmd, **kw):
        assert kw["timeout"] == 5
        raise subprocess.TimeoutExpired(cmd, kw["timeout"])
    monkeypatch.setattr(master.subprocess, "run", hang)
    with pytest.raises(master.MediaError, match="stopped responding"):
        master._ffmpeg(["-i", "x.wav", "y.m4a"], timeout=5)
