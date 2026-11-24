from __future__ import annotations

import subprocess
import wave
from pathlib import Path

import pytest

from filmkit.media import MediaError
from storykit.music import prep
from storykit.render.encode import measure_loudness


def _ff(*args: str) -> None:
    subprocess.run(["ffmpeg", "-nostdin", "-y", "-loglevel", "error", *args], check=True, stdin=subprocess.DEVNULL)


def _tone(path: Path, seconds: float, *, lead: float = 0.0, trail: float = 0.0, db: float = -8.0) -> Path:
    af = f"volume={db + 18}dB"  # sine is generated at -18 dBFS; db is the peak level
    if lead:
        af += f",adelay={int(lead * 1000)}:all=1"
    if trail:
        af += f",apad=pad_dur={trail}"
    _ff("-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}:sample_rate=48000", "-af", af,
        "-ac", "2", "-c:a", "pcm_s16le", str(path))
    return path


def _tone_hole(path: Path, hole: float) -> Path:
    fc = (f"sine=frequency=440:duration=4:sample_rate=48000[a];anullsrc=r=48000:cl=mono,atrim=0:{hole}[h];"
          "sine=frequency=440:duration=4:sample_rate=48000[b];[a][h][b]concat=n=3:v=0:a=1")
    _ff("-filter_complex", fc, "-ac", "2", "-c:a", "pcm_s16le", str(path))
    return path


def _dur(path: Path) -> float:
    with wave.open(str(path), "rb") as w:
        return w.getnframes() / w.getframerate()


def test_duration_of(tmp_path):
    assert prep.duration_of(_tone(tmp_path / "a.wav", 3)) == pytest.approx(3, abs=0.02)


def test_trim_silence_both_ends(tmp_path):
    src = _tone(tmp_path / "a.wav", 6, lead=2, trail=7)
    assert _dur(src) == pytest.approx(15, abs=0.05)
    n = prep.trim_silence(src, tmp_path / "b.wav", silence_db=-50)
    assert n == pytest.approx(6, abs=0.05)
    assert _dur(tmp_path / "b.wav") == pytest.approx(6, abs=0.05)


def test_find_gaps(tmp_path):
    gaps = prep.find_gaps(_tone_hole(tmp_path / "a.wav", 3.5), silence_db=-50, min_s=3)
    assert len(gaps) == 1
    assert gaps[0][0] == pytest.approx(4, abs=0.1) and gaps[0][1] == pytest.approx(7.5, abs=0.1)
    assert prep.find_gaps(_tone_hole(tmp_path / "b.wav", 2), silence_db=-50, min_s=3) == []


def test_level_bed_hits_target(tmp_path):
    src = _tone(tmp_path / "a.wav", 20, db=-2)
    prep.level_bed(src, tmp_path / "b.wav", bed_lufs=-24)
    assert measure_loudness(tmp_path / "b.wav")["input_i"] == pytest.approx(-24, abs=1)


def _concat(out: Path, *parts: Path) -> Path:
    args = [x for q in parts for x in ("-i", str(q))]
    _ff(*args, "-filter_complex", f"concat=n={len(parts)}:v=0:a=1", "-c:a", "pcm_s16le", str(out))
    return out


def test_level_bed_steadies_step_signal(tmp_path):
    j = _concat(tmp_path / "j.wav", _tone(tmp_path / "s.wav", 15, db=-25), _tone(tmp_path / "l.wav", 15, db=-3))
    assert prep.loudness_range(j) > 15
    prep.level_bed(j, tmp_path / "o.wav", bed_lufs=-24)
    assert prep.loudness_range(tmp_path / "o.wav") <= 6
    assert measure_loudness(tmp_path / "o.wav")["input_i"] == pytest.approx(-24, abs=1)


def test_level_bed_quiet_intro_outro(tmp_path):
    q = lambda n: _tone(tmp_path / n, 20, db=-30 + 0)
    j = _concat(tmp_path / "j.wav", q("a.wav"), _tone(tmp_path / "b.wav", 60, db=-12), q("c.wav"))
    before = prep.loudness_range(j)
    prep.level_bed(j, tmp_path / "o.wav", bed_lufs=-24)
    assert prep.loudness_range(tmp_path / "o.wav") <= before
    assert measure_loudness(tmp_path / "o.wav")["input_i"] == pytest.approx(-24, abs=1)


def test_trim_silence_all_silent(tmp_path):
    src = tmp_path / "quiet.wav"
    _ff("-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-t", "3", "-c:a", "pcm_s16le", str(src))
    with pytest.raises(MediaError, match="quiet.wav"):
        prep.trim_silence(src, tmp_path / "o.wav", silence_db=-45)
    assert not (tmp_path / "o.wav").exists()


def test_join_halves(tmp_path):
    prep.join_halves(_tone(tmp_path / "a.wav", 10), _tone(tmp_path / "b.wav", 10), tmp_path / "o.wav")
    assert _dur(tmp_path / "o.wav") == pytest.approx(16, abs=0.05)


def test_loop_to(tmp_path):
    prep.loop_to(_tone(tmp_path / "a.wav", 5), tmp_path / "o.wav", length_s=12)
    assert _dur(tmp_path / "o.wav") == pytest.approx(12, abs=0.02)


def test_to_check_wav(tmp_path):
    prep.to_check_wav(_tone(tmp_path / "a.wav", 2), tmp_path / "o.wav")
    with wave.open(str(tmp_path / "o.wav"), "rb") as w:
        assert (w.getnchannels(), w.getframerate()) == (1, 16000)


def test_outputs_are_48k_stereo(tmp_path):
    prep.loop_to(_tone(tmp_path / "a.wav", 5), tmp_path / "o.wav", length_s=7)
    with wave.open(str(tmp_path / "o.wav"), "rb") as w:
        assert (w.getnchannels(), w.getframerate(), w.getsampwidth()) == (2, 48000, 2)


def test_missing_file_names_path(tmp_path):
    ghost = tmp_path / "ghost.wav"
    for call in (lambda: prep.duration_of(ghost), lambda: prep.trim_silence(ghost, tmp_path / "o.wav", silence_db=-50),
                 lambda: prep.find_gaps(ghost, silence_db=-50, min_s=1), lambda: prep.loudness_range(ghost),
                 lambda: prep.level_bed(ghost, tmp_path / "o.wav", bed_lufs=-24),
                 lambda: prep.to_check_wav(ghost, tmp_path / "o.wav")):
        with pytest.raises(MediaError, match="ghost.wav"):
            call()


def _padded_loudness(path: Path, tmp_path: Path) -> float:
    padded = tmp_path / "measure.wav"
    _ff("-i", str(path), "-af", "apad=whole_dur=0.5", "-c:a", "pcm_s16le", str(padded))
    return measure_loudness(padded)["input_i"]


def test_level_effect_short_hit_lands_on_target_by_the_padded_convention(tmp_path):
    src = _tone(tmp_path / "hit.wav", 0.3, db=-6.0)
    prep.level_effect(src, tmp_path / "out.wav", lufs=-28)
    assert _padded_loudness(tmp_path / "out.wav", tmp_path) == pytest.approx(-28, abs=1.5)
    assert prep.duration_of(tmp_path / "out.wav") == pytest.approx(0.3, abs=0.03)


def test_level_effect_never_exceeds_the_true_peak_ceiling(tmp_path):
    src = _tone(tmp_path / "loud.wav", 0.3, db=-1.0)
    prep.level_effect(src, tmp_path / "out.wav", lufs=-10, ceiling_db=-3.0)
    padded = tmp_path / "p.wav"
    _ff("-i", str(tmp_path / "out.wav"), "-af", "apad=whole_dur=0.5", "-c:a", "pcm_s16le", str(padded))
    assert measure_loudness(padded)["input_tp"] <= -3.0 + 0.2


def _hit(path: Path, seconds: float = 2.0) -> Path:
    _ff("-f", "lavfi", "-i", f"sine=frequency=300:duration={seconds}:sample_rate=48000",
        "-af", "volume=12dB,afade=t=out:st=0:d=" + str(seconds) + ":curve=exp", "-ac", "2", "-c:a", "pcm_s16le",
        str(path))
    return path


def _rms_db(path: Path, start: float, length: float) -> float:
    err = subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-i", str(path), "-af",
                          f"atrim={start}:{start + length},astats=metadata=0", "-f", "null", "-"],
                         capture_output=True, text=True, stdin=subprocess.DEVNULL).stderr
    return float(err.split("Overall")[-1].split("RMS level dB:")[1].split()[0])


def test_level_effect_keeps_the_attack_to_tail_difference(tmp_path):
    src = _hit(tmp_path / "hit.wav")
    before = _rms_db(src, 0.0, 0.1) - _rms_db(src, 1.0, 0.1)
    assert before > 6                                       # the source really decays
    prep.level_effect(src, tmp_path / "out.wav", lufs=-28)
    after = _rms_db(tmp_path / "out.wav", 0.0, 0.1) - _rms_db(tmp_path / "out.wav", 1.0, 0.1)
    assert after == pytest.approx(before, abs=1.0)
    # the bed chain would have flattened it
    prep.level_bed(src, tmp_path / "bed.wav", bed_lufs=-28)
    flat = _rms_db(tmp_path / "bed.wav", 0.0, 0.1) - _rms_db(tmp_path / "bed.wav", 1.0, 0.1)
    assert flat < before - 1.0
