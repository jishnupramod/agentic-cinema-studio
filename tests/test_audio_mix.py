import subprocess
import wave
from pathlib import Path

import pytest

from filmkit.audio import mix
from filmkit.audio.prep import duration_of


def _noise(path: Path, seconds: float) -> Path:
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                    f"anoisesrc=d={seconds}:a=0.1", "-ar", "48000", "-ac", "2", str(path)], check=True)
    return path


def test_merge_windows_pads_clips_and_merges():
    assert mix.merge_windows([(1.0, 2.0), (2.5, 3.0), (8.0, 9.9)], 10.0) == [
        pytest.approx((0.75, 3.35)), pytest.approx((7.75, 10.0))]
    assert mix.merge_windows([], 5.0) == []


def test_storykit_duck_windows_is_merge_windows(tmp_path):
    from storykit.music import mix as sk
    assert sk.envelope_value is mix.envelope_value and sk.mix_layers is mix.mix_layers
    from storykit.sound import mix as sks
    assert sks.Placed is mix.Placed and sks.place is mix.place


def test_ambience_placements_loop_and_crossfade_touching_spans(tmp_path):
    a, b = _noise(tmp_path / "a.wav", 5.0), _noise(tmp_path / "b.wav", 30.0)
    placed, missing = mix.ambience_placements([("a01", 0.0, 12.0), ("a02", 12.0, 20.0), ("a03", 25.0, 30.0)],
                                              {"a01": a, "a02": b}.get, tmp_path / "work")
    assert missing == ["a03"]
    first, second = placed
    assert first.start == 0.0 and first.length == pytest.approx(12.75) and first.curve == "qsin"
    assert duration_of(first.path) == pytest.approx(12.75, abs=0.02)          # looped
    assert second.start == pytest.approx(11.25) and second.path == b


def test_write_placed_trims_fades_and_cuts_at_the_end(tmp_path):
    src = _noise(tmp_path / "n.wav", 4.0)
    dst = tmp_path / "out.wav"
    mix.write_placed(mix.Placed(src, 8.0, 4.0, 0.01, 0.15, cue="e01"), 10.0, dst)
    assert duration_of(dst) == pytest.approx(2.0, abs=0.01)
    with wave.open(str(dst)) as w:
        assert w.getnchannels() == 2 and w.getframerate() == 48000
