"""Music under the voice: timeline-based ducking envelope, the stitched music track, and the final sum."""
from __future__ import annotations

from pathlib import Path

from filmkit.audio.mix import (HEADROOM_DB, LEAD_S, MERGE_S, RAMP_S, TAIL_S, envelope_value,  # noqa: F401
                               merge_windows, mix_layers, write_envelope)
from filmkit.media import MediaError

from ..render.encode import RATE, _ffmpeg
from ..timeline import Timeline
from .plan import CROSS_S, CueSpan
from .prep import _atomic_out, duration_of
from .takes import cue_audio

FADE_IN_S, FADE_OUT_S = 1.5, 3.0


def duck_windows(timeline: Timeline) -> list[tuple[float, float]]:
    """Where the music must be down: every spoken line, padded, clipped to the timeline, near ones merged."""
    return merge_windows([(ln.start, ln.start + ln.duration) for pb in timeline.beats for ln in pb.lines
                          if ln.file is not None], timeline.total)


def build_music_track(project, timeline: Timeline, spans: list[CueSpan], dst: Path, work: Path) -> list[str]:
    """A stereo 48 kHz track as long as the timeline: each cue's bed on its span, faded in at the start, out at
    the end and equal-power crossfaded across chapter boundaries. Returns the ids of cues with no usable audio."""
    work.mkdir(parents=True, exist_ok=True)
    total = timeline.total
    missing: list[str] = []
    inputs: list[Path] = []
    chains: list[str] = []
    for span in spans:
        bed = cue_audio(project, span.id, span, project.story.music)
        if bed is None:
            missing.append(span.id)
            continue
        first, last = span.first, span.last  # bed_need(span) is what this plays of the bed
        early = 0.0 if first else CROSS_S / 2
        try:
            avail = duration_of(bed)
        except MediaError:
            missing.append(span.id)
            continue
        start = span.start - early
        want_end = total if last else span.end + CROSS_S / 2
        length = max(0.05, min(want_end - start, avail))
        fades = []
        if first:
            fades.append(f"afade=t=in:st=0:d={min(FADE_IN_S, length):.3f}")
        else:
            fades.append(f"afade=t=in:st=0:d={min(CROSS_S, length):.3f}:curve=qsin")
        end_at = start + length
        if last:
            d = min(FADE_OUT_S, length, max(0.05, total - span.start))
            fades.append(f"afade=t=out:st={max(0.0, end_at - d - start):.3f}:d={d:.3f}")
        else:
            d = min(CROSS_S, max(0.05, end_at - (span.end - CROSS_S / 2)))
            fades.append(f"afade=t=out:st={max(0.0, length - d):.3f}:d={d:.3f}:curve=qsin")
        k = len(inputs)
        inputs.append(bed)
        chains.append(f"[{k}:a]aresample={RATE},aformat=channel_layouts=stereo,atrim=0:{length:.4f},"
                      f"asetpts=PTS-STARTPTS,{','.join(fades)},adelay={max(0.0, start) * 1000:.3f}|"
                      f"{max(0.0, start) * 1000:.3f}[s{k}]")
    args: list[str] = []
    if not inputs:
        args += ["-f", "lavfi", "-i", f"anullsrc=r={RATE}:cl=stereo"]
        graph = f"[0:a]atrim=0:{total:.4f},asetpts=PTS-STARTPTS[out]"
    else:
        for p in inputs:
            args += ["-i", str(p)]
        mixed = "".join(f"[s{k}]" for k in range(len(inputs)))
        graph = (";".join(chains) + f";{mixed}amix=inputs={len(inputs)}:normalize=0:duration=longest,"
                 f"apad=whole_dur={total:.4f},atrim=0:{total:.4f}[out]")
    _atomic_out(dst, lambda tmp: _ffmpeg([*args, "-filter_complex", graph, "-map", "[out]", "-ar", str(RATE),
                                          "-ac", "2", "-c:a", "pcm_s16le", str(tmp)]))
    return missing


def mix_with_voice(voice_wav: Path, music_wav: Path, envelope_wav: Path, dst: Path) -> None:
    """music x envelope, summed with the mono voice (see mix_layers)."""
    mix_layers(voice_wav, [(music_wav, envelope_wav)], dst)
