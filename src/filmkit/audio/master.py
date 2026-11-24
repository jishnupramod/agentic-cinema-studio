"""ffmpeg helpers and the master loudness chain shared by storykit and filmkit: placing clips on a mono track,
measuring loudness, the oversampled limiter and two-pass loudnorm. Every WAV written here is 48 kHz s16."""
from __future__ import annotations

import json
import math
import shutil
import subprocess
import tempfile
import wave
from pathlib import Path

from ..media import MediaError, stalled_message

RATE = 48000


def _ffmpeg(args: list[str], *, timeout: float | None = None) -> None:
    try:
        subprocess.run(["ffmpeg", "-nostdin", "-y", "-loglevel", "error", *args], check=True, capture_output=True,
                       text=True, stdin=subprocess.DEVNULL, timeout=timeout)
    except FileNotFoundError as e:
        raise MediaError("ffmpeg not found on PATH") from e
    except subprocess.TimeoutExpired as e:      # run() has already killed it
        raise MediaError(stalled_message(timeout)) from e
    except subprocess.CalledProcessError as e:
        raise MediaError(f"ffmpeg failed: {e.stderr.strip()[-500:]}") from e


def _ffmpeg_stderr(args: list[str]) -> str:
    try:
        r = subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", *args], check=True, capture_output=True,
                           text=True, stdin=subprocess.DEVNULL)
    except FileNotFoundError as e:
        raise MediaError("ffmpeg not found on PATH") from e
    except subprocess.CalledProcessError as e:
        raise MediaError(f"ffmpeg failed: {e.stderr.strip()[-500:]}") from e
    return r.stderr


def _write_wav(path: Path, data: bytes | bytearray) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(bytes(data))


def place_audio(clips: list[tuple[float, Path]], total_s: float, out_wav: Path, work_dir: Path) -> None:
    work_dir.mkdir(parents=True, exist_ok=True)
    buf = bytearray(round(total_s * RATE) * 2)
    for i, (start, src) in enumerate(clips):
        conv = work_dir / f"clip{i:04d}.wav"
        _ffmpeg(["-i", str(src), "-ar", str(RATE), "-ac", "1", "-c:a", "pcm_s16le", str(conv)])
        with wave.open(str(conv), "rb") as w:
            data = w.readframes(w.getnframes())
        at = round(start * RATE) * 2
        data = data[:max(0, len(buf) - at)]
        buf[at:at + len(data)] = data
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    _write_wav(out_wav, buf)


LOUDNORM_I, LOUDNORM_TP, LIMITER_DBFS = -14.0, -1.5, -2.0
LIMITER_PASSES, LOUDNORM_SLACK = 4, 0.3
LOUDNORM_TARGET = "I=-14:TP=-1.5:LRA=11"
_MEASURED = {"input_i": "measured_I", "input_tp": "measured_TP", "input_lra": "measured_LRA",
             "input_thresh": "measured_thresh", "target_offset": "offset"}


def parse_loudnorm_json(stderr: str) -> dict[str, float] | None:
    """The five numbers from the last JSON block loudnorm prints, or None if absent or not finite."""
    start, end = stderr.rfind("{"), stderr.rfind("}")
    if start < 0 or end < start:
        return None
    try:
        raw = json.loads(stderr[start:end + 1])
        got = {k: float(raw[k]) for k in _MEASURED}
    except (ValueError, KeyError, TypeError):
        return None
    return got if all(math.isfinite(v) for v in got.values()) else None


def measure_loudness(wav: Path) -> dict[str, float] | None:
    err = _ffmpeg_stderr(["-i", str(wav), "-af", f"loudnorm={LOUDNORM_TARGET}:print_format=json", "-f", "null", "-"])
    return parse_loudnorm_json(err)


def limiter_pass(in_wav: Path, gain: float, dest: Path) -> dict[str, float] | None:
    """Gain then peak-limit in_wav into dest and measure the result; None if the measurement is unusable.
    The limiter runs 4× oversampled so it catches inter-sample (true) peaks, not just sample peaks: with music
    under the voice, sample-only limiting left true peaks near 0 dBTP and the final trim gave back ~1.5 LU."""
    limit = 10 ** (LIMITER_DBFS / 20)
    _ffmpeg(["-i", str(in_wav), "-af", f"aresample={RATE * 4},volume={gain:.3f}dB,alimiter=limit={limit:.5f}:"
             f"attack=1:release=50:level=false,aresample={RATE}", "-ar", str(RATE), "-ac", "1", "-c:a", "pcm_s16le",
             str(dest)])
    return measure_loudness(dest)


def loudnorm(in_wav: Path, out_wav: Path, total_s: float | None = None) -> None:
    with wave.open(str(in_wav), "rb") as w:
        silent = not any(w.readframes(w.getnframes()))
    if silent:
        shutil.copyfile(in_wav, out_wav)
        return
    if total_s is None:
        with wave.open(str(in_wav), "rb") as w:
            total_s = w.getnframes() / w.getframerate()
    m = measure_loudness(in_wav)
    src, extra = in_wav, ""
    if m is None:  # unmeasurable: single-pass dynamic mode rather than failing the render
        flt = f"loudnorm={LOUDNORM_TARGET}"
    else:
        gain = LOUDNORM_I - m["input_i"]
        if m["input_tp"] + gain <= LOUDNORM_TP:
            vals = ":".join(f"{_MEASURED[k]}={m[k]:.2f}" for k in _MEASURED)
            flt = f"loudnorm={LOUDNORM_TARGET}:{vals}:linear=true:print_format=none"
        else:
            # linear gain would break the true-peak ceiling and loudnorm would drop to dynamic mode and undershoot:
            # gain and limit the peaks, re-measure, and raise the gain by the shortfall (the limiter eats loudness
            # when it works hard), then trim
            work = Path(tempfile.mkdtemp(prefix="loudnorm-", dir=out_wav.parent))
            try:
                tries: list[tuple[float, Path, dict[str, float]]] = []
                for k in range(LIMITER_PASSES):
                    got = limiter_pass(in_wav, gain, work / f"limited{k}.wav")
                    if got is None:
                        break
                    tries.append((got["input_i"], work / f"limited{k}.wav", got))
                    if abs(got["input_i"] - LOUDNORM_I) <= LOUDNORM_SLACK:
                        break
                    gain += LOUDNORM_I - got["input_i"]
                if tries:
                    ok = [t for t in tries if t[0] <= LOUDNORM_I + LOUDNORM_SLACK]
                    i_best, src, m2 = max(ok, key=lambda t: t[0]) if ok else min(tries, key=lambda t: t[0])
                    trim = min(LOUDNORM_I - m2["input_i"], LOUDNORM_TP - m2["input_tp"])
                    extra = f"volume={trim:.3f}dB"
            except MediaError:
                src = in_wav
            if src is in_wav:
                shutil.rmtree(work, ignore_errors=True)
                flt = f"loudnorm={LOUDNORM_TARGET}"
            else:
                flt = extra
    # loudnorm resamples to 192 kHz internally and can shave a few ms; pad, then cut to exactly total_s
    try:
        _ffmpeg(["-i", str(src), "-af", f"{flt},apad", "-ar", str(RATE), "-ac", "1",
                 "-t", f"{total_s:.6f}", "-c:a", "pcm_s16le", str(out_wav)])
    finally:
        if src is not in_wav:
            shutil.rmtree(src.parent, ignore_errors=True)
