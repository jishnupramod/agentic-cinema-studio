"""Audio preparation for generated sound: trim, level, gap-finding, joining, looping.

Generated cues start with silence, stop early, have rests and swing in loudness; these ffmpeg helpers fix that.
Every output except `to_check_wav` is 48 kHz stereo s16 WAV.
"""
from __future__ import annotations

import math
import re
import tempfile
from pathlib import Path

from ..media import MediaError
from .master import RATE, _ffmpeg, _ffmpeg_stderr, measure_loudness

BED_TP = -3.0
_OUT = ["-ar", str(RATE), "-ac", "2", "-c:a", "pcm_s16le"]


def _need(path: Path) -> None:
    if not Path(path).is_file():
        raise MediaError(f"audio file not found: {path}")


def _run(src: Path, args: list[str]) -> None:
    try:
        _ffmpeg(args)
    except MediaError as e:
        raise MediaError(f"{src}: {e}") from e


def _stderr(src: Path, args: list[str]) -> str:
    try:
        return _ffmpeg_stderr(args)
    except MediaError as e:
        raise MediaError(f"{src}: {e}") from e


def duration_of(path: Path) -> float:
    _need(path)
    err = _stderr(path, ["-i", str(path), "-f", "null", "-"])
    m = re.findall(r"time=(\d+):(\d+):(\d+(?:\.\d+)?)", err)
    if not m:
        raise MediaError(f"cannot read duration of {path}")
    h, mi, s = m[-1]
    return int(h) * 3600 + int(mi) * 60 + float(s)


def _atomic_out(dst: Path, build) -> None:
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".tmp.wav")
    try:
        build(tmp)
        tmp.replace(dst)
    finally:
        tmp.unlink(missing_ok=True)


def trim_silence(src: Path, dst: Path, *, silence_db: float) -> float:
    _need(src)
    cut = (f"silenceremove=start_periods=1:start_threshold={silence_db}dB:start_silence=0:detection=peak")

    def build(t: Path) -> None:
        _run(src, ["-i", str(src), "-af", f"{cut},areverse,{cut},areverse", *_OUT, str(t)])
        try:
            empty = duration_of(t) < 0.01
        except MediaError:
            empty = True
        if empty:
            raise MediaError(f"{src}: nothing above {silence_db:g} dB")

    _atomic_out(dst, build)
    return duration_of(dst)


def find_gaps(path: Path, *, silence_db: float, min_s: float) -> list[tuple[float, float]]:
    _need(path)
    err = _stderr(path, ["-i", str(path), "-af", f"silencedetect=noise={silence_db}dB:d={min_s}", "-f", "null", "-"])
    starts = [float(x) for x in re.findall(r"silence_start: (-?[\d.]+)", err)]
    ends = [float(x) for x in re.findall(r"silence_end: (-?[\d.]+)", err)]
    if len(ends) < len(starts):
        ends.append(duration_of(path))
    return [(max(0.0, a), b) for a, b in zip(starts, ends)]


def loudness_range(path: Path) -> float | None:
    _need(path)
    err = _stderr(path, ["-i", str(path), "-af", "ebur128", "-f", "null", "-"])
    m = re.findall(r"LRA:\s+(-?[\d.]+)\s+LU", err)
    return float(m[-1]) if m else None


def _measure(src: Path, wav: Path) -> dict[str, float] | None:
    try:
        return measure_loudness(wav)
    except MediaError as e:
        raise MediaError(f"{src}: {e}") from e


def level_bed(src: Path, dst: Path, *, bed_lufs: float) -> None:
    """Steady bed at bed_lufs: pre-gain, compress, dynamic loudnorm (on purpose: it reduces range), trim to level."""
    _need(src)

    def build(out: Path) -> None:
        with tempfile.TemporaryDirectory(prefix="bed-", dir=out.parent) as d:
            m = _measure(src, src)
            pre = bed_lufs - m["input_i"] if m else 0.0
            thr = 10 ** ((bed_lufs - 10) / 20)
            mid = Path(d) / "mid.wav"
            _run(src, ["-i", str(src), "-af", f"volume={pre:.3f}dB,acompressor=threshold={thr:.5f}:ratio=3:"
                       f"attack=20:release=250,loudnorm=I={bed_lufs}:TP={BED_TP}:LRA=5", *_OUT, str(mid)])
            m2 = _measure(src, mid)
            trim = min(bed_lufs - m2["input_i"], BED_TP - m2["input_tp"]) if m2 else 0.0
            _run(src, ["-i", str(mid), "-af", f"volume={trim:.3f}dB", *_OUT, str(out)])

    _atomic_out(dst, build)


EFFECT_MEASURE_S = 0.5


def level_effect(src: Path, dst: Path, *, lufs: float, ceiling_db: float = BED_TP) -> None:
    """A spot effect at `lufs` by ONE linear gain, with no compression, so its attack survives.

    Convention: the loudness is the integrated loudness of the clip padded with silence to at least 0.5 s (EBU R128
    cannot measure under 0.4 s and reads -70 LUFS); the padding is silent, so a 0.3 s hit reads about 1-2 dB lower
    than its own level and is played that much louder than a long sound of the same figure. The gain is then
    reduced, never compressed, so the true peak stays at or below `ceiling_db`."""
    _need(src)

    def build(out: Path) -> None:
        with tempfile.TemporaryDirectory(prefix="fx-", dir=out.parent) as d:
            padded = Path(d) / "padded.wav"
            _run(src, ["-i", str(src), "-af", f"apad=whole_dur={EFFECT_MEASURE_S}", *_OUT, str(padded)])
            m = _measure(src, padded)
            if m is None or m["input_i"] < -69:
                raise MediaError(f"{src}: cannot measure the loudness of this effect")
            gain = min(lufs - m["input_i"], ceiling_db - m["input_tp"])
            _run(src, ["-i", str(src), "-af", f"volume={gain:.3f}dB", *_OUT, str(out)])

    _atomic_out(dst, build)


def join_halves(a: Path, b: Path, dst: Path, *, crossfade_s: float = 4.0) -> None:
    _need(a)
    _need(b)
    fc = f"[0:a][1:a]acrossfade=d={crossfade_s}:c1=qsin:c2=qsin"
    _atomic_out(dst, lambda t: _run(a, ["-i", str(a), "-i", str(b), "-filter_complex", fc, *_OUT, str(t)]))


def loop_to(src: Path, dst: Path, *, length_s: float, crossfade_s: float = 2.0) -> None:
    _need(src)
    one = duration_of(src)
    if one <= crossfade_s:
        raise MediaError(f"{src}: {one:.1f}s is too short to loop with a {crossfade_s}s crossfade")
    n = 1 if one >= length_s else 1 + math.ceil((length_s - one) / (one - crossfade_s))
    inputs = [x for _ in range(n) for x in ("-i", str(src))]
    if n == 1:
        fc = "[0:a]anull"
    else:
        parts, prev = [], "0:a"
        for i in range(1, n):
            out = f"x{i}"
            parts.append(f"[{prev}][{i}:a]acrossfade=d={crossfade_s}:c1=qsin:c2=qsin[{out}]")
            prev = out
        fc = ";".join(parts).rsplit("[", 1)[0]  # last stage unlabelled
    _atomic_out(dst, lambda t: _run(src, [*inputs, "-filter_complex", fc, "-t", f"{length_s:.6f}", *_OUT, str(t)]))


def to_check_wav(src: Path, dst: Path) -> None:
    _need(src)
    _atomic_out(dst, lambda t: _run(src, ["-i", str(src), "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", str(t)]))
