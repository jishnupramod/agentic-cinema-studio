"""Mixing shared by storykit and filmkit: duck windows and envelopes, the voice-plus-layers sum, and placing
prepared sounds (ambience beds looped and crossfaded, effects) on a stereo track."""
from __future__ import annotations

import struct
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from ..media import MediaError
from .master import RATE, _ffmpeg
from .prep import _atomic_out, duration_of, loop_to

LEAD_S, TAIL_S, RAMP_S, MERGE_S = 0.25, 0.35, 0.30, 0.60
HEADROOM_DB = 6.0  # taken off the sum before the 16-bit write; the loudnorm that follows gains it back
AMBIENCE_FADE_S = 1.5
EFFECT_FADE_IN_S, EFFECT_FADE_OUT_S = 0.01, 0.15
LOOP_CROSS_S = 2.0  # the ambience loop crossfade


def merge_windows(spans: list[tuple[float, float]], total: float) -> list[tuple[float, float]]:
    """Where layers must be down: each (start, end) speech span padded by LEAD_S/TAIL_S, clipped to [0, total],
    sorted, and windows closer than MERGE_S merged."""
    raw = sorted((max(0.0, s - LEAD_S), min(total, e + TAIL_S)) for s, e in spans)
    out: list[tuple[float, float]] = []
    for s, e in raw:
        if out and s - out[-1][1] < MERGE_S:
            out[-1] = (out[-1][0], max(out[-1][1], e))
        else:
            out.append((s, e))
    return out


def envelope_value(t: float, windows: list[tuple[float, float]], duck_db: float) -> float:
    """Linear gain at time t: 1.0 away from speech, the ducked gain inside a window, gain-linear ramps outside."""
    low = 10 ** (-duck_db / 20)
    gain = 1.0
    for s, e in windows:
        d = max(s - t, t - e, 0.0)
        g = low if d <= 0 else low + (1.0 - low) * d / RAMP_S if d < RAMP_S else 1.0
        gain = min(gain, g)
    return gain


def write_envelope(path: Path, windows: list[tuple[float, float]], total_s: float, duck_db: float,
                   rate: int = 1000) -> None:
    n = round(total_s * rate)
    gains = [1.0] * n
    for w in windows:
        for i in range(max(0, int((w[0] - RAMP_S) * rate)), min(n, int((w[1] + RAMP_S) * rate) + 2)):
            gains[i] = min(gains[i], envelope_value(i / rate, [w], duck_db))
    data = struct.pack(f"<{n}h", *(round(g * 32767) for g in gains))

    def build(tmp: Path) -> None:
        with wave.open(str(tmp), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(rate)
            w.writeframes(data)

    _atomic_out(path, build)


def mix_layers(voice_wav: Path, layers: list[tuple[Path, Path]], dst: Path) -> None:
    """Each (stereo track, envelope) layer folded to mono at 0.707*(L+R) and multiplied by its envelope, summed with
    the mono voice, written as 48 kHz mono s16 with HEADROOM_DB to spare."""
    args = ["-i", str(voice_wav)]
    parts: list[str] = [f"[0:a]aresample={RATE},aformat=channel_layouts=mono[v]"]
    for k, (track, env) in enumerate(layers):
        t, e = 1 + 2 * k, 2 + 2 * k
        args += ["-i", str(track), "-i", str(env)]
        parts.append(f"[{t}:a]aresample={RATE},aformat=channel_layouts=stereo,pan=mono|c0=0.7071*c0+0.7071*c1[m{k}]")
        parts.append(f"[{e}:a]aresample={RATE},aformat=channel_layouts=mono[e{k}]")
        parts.append(f"[m{k}][e{k}]amultiply[d{k}]")
    ins = "[v]" + "".join(f"[d{k}]" for k in range(len(layers)))
    parts.append(f"{ins}amix=inputs={1 + len(layers)}:normalize=0:duration=first,volume=-{HEADROOM_DB:g}dB[out]")
    _atomic_out(dst, lambda tmp: _ffmpeg([*args, "-filter_complex", ";".join(parts), "-map", "[out]",
                                          "-ar", str(RATE), "-ac", "1", "-c:a", "pcm_s16le", str(tmp)]))


@dataclass(frozen=True)
class Placed:
    path: Path
    start: float
    length: float
    fade_in: float
    fade_out: float
    curve: str = "tri"
    cue: str = ""


def place(clips: list[Placed], total: float, dst: Path) -> None:
    """A stereo 48 kHz track `total` seconds long with each clip at its start, trimmed to its length and faded."""
    args: list[str] = []
    chains: list[str] = []
    for k, c in enumerate(clips):
        args += ["-i", str(c.path)]
        length = max(0.05, min(c.length, total - max(0.0, c.start)))  # past the end: fade out before the cut
        fi, fo = min(c.fade_in, length / 2), min(c.fade_out, length / 2)
        delay = max(0.0, c.start) * 1000
        chains.append(f"[{k}:a]aresample={RATE},aformat=channel_layouts=stereo,atrim=0:{length:.4f},"
                      f"asetpts=PTS-STARTPTS,afade=t=in:st=0:d={fi:.3f}:curve={c.curve},"
                      f"afade=t=out:st={length - fo:.4f}:d={fo:.3f}:curve={c.curve},"
                      f"adelay={delay:.3f}|{delay:.3f}[s{k}]")
    if not clips:
        args = ["-f", "lavfi", "-i", f"anullsrc=r={RATE}:cl=stereo"]
        graph = f"[0:a]atrim=0:{total:.4f},asetpts=PTS-STARTPTS[out]"
    else:
        mixed = "".join(f"[s{k}]" for k in range(len(clips)))
        graph = (";".join(chains) + f";{mixed}amix=inputs={len(clips)}:normalize=0:duration=longest,"
                 f"apad=whole_dur={total:.4f},atrim=0:{total:.4f}[out]")
    _atomic_out(dst, lambda tmp: _ffmpeg([*args, "-filter_complex", graph, "-map", "[out]", "-ar", str(RATE),
                                          "-ac", "2", "-c:a", "pcm_s16le", str(tmp)]))


def ambience_placements(spans: list[tuple[str, float, float]], audio_for: Callable[[str], Path | None],
                        work: Path) -> tuple[list[Placed], list[str]]:
    """One clip per (cue id, start, end) span; touching spans overlap by the fade and crossfade (qsin); a bed
    shorter than its span is looped with LOOP_CROSS_S crossfades. Returns (placed, ids with no usable audio)."""
    spans = sorted(spans, key=lambda s: s[1])
    out: list[Placed] = []
    missing: list[str] = []
    for i, (cue_id, a, b) in enumerate(spans):
        audio = audio_for(cue_id)
        if audio is None:
            missing.append(cue_id)
            continue
        joins_before = i > 0 and spans[i - 1][2] >= a - 1e-6
        joins_after = i + 1 < len(spans) and spans[i + 1][1] <= b + 1e-6
        start = a - (AMBIENCE_FADE_S / 2 if joins_before else 0.0)
        end = b + (AMBIENCE_FADE_S / 2 if joins_after else 0.0)
        length = end - start
        try:
            if duration_of(audio) < length:
                looped = Path(work) / f"{cue_id}.loop.wav"
                Path(work).mkdir(parents=True, exist_ok=True)
                loop_to(audio, looped, length_s=length, crossfade_s=LOOP_CROSS_S)
                audio = looped
        except MediaError:
            missing.append(cue_id)
            continue
        curve = "qsin" if (joins_before or joins_after) else "tri"
        out.append(Placed(audio, start, length, AMBIENCE_FADE_S, AMBIENCE_FADE_S, curve, cue_id))
    return out, missing


def write_placed(placed: Placed, total: float, dst: Path) -> None:
    """One placed clip as its own stereo 48 kHz file: trimmed to its length (cut at `total`) and faded."""
    length = max(0.05, min(placed.length, total - max(0.0, placed.start)))
    fi, fo = min(placed.fade_in, length / 2), min(placed.fade_out, length / 2)
    flt = (f"aresample={RATE},aformat=channel_layouts=stereo,atrim=0:{length:.4f},asetpts=PTS-STARTPTS,"
           f"afade=t=in:st=0:d={fi:.3f}:curve={placed.curve},"
           f"afade=t=out:st={length - fo:.4f}:d={fo:.3f}:curve={placed.curve}")
    _atomic_out(dst, lambda tmp: _ffmpeg(["-i", str(placed.path), "-af", flt, "-c:a", "pcm_s16le", str(tmp)]))
