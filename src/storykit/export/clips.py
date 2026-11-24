"""Per-beat clips and the trimmed music files for the Resolve export."""
from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Literal

from filmkit.audio.mix import write_placed

from ..music.plan import CueSpan
from ..project import StoryError
from ..music.prep import _atomic_out, duration_of
from ..music.takes import cue_audio
from ..render.encode import RATE, _ffmpeg, render_beat_clip
from ..timeline import Timeline

FPS = 30
FADE_IN_S, FADE_OUT_S = 1.5, 3.0


def export_clips(project, timeline: Timeline, dest: Path, *,
                 progress: Callable[[int, int], None] | None = None) -> list[tuple[Path, float, float]]:
    """One silent clip per beat in dest, each with a half-crossfade handle each side. Returns
    (file, head handle seconds, clip length seconds) in beat order."""
    handle = project.story.timing.crossfade_s / 2
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    out = []
    for i, pb in enumerate(timeline.beats):
        path = dest / f"{pb.beat.id}.mp4"
        head, length = render_beat_clip(project, timeline, i, path, handle_s=handle, fps=FPS)
        out.append((path, head, length))
        if progress:
            progress(i + 1, len(timeline.beats))
    return out


def export_music(project, spans: list[CueSpan], dest: Path) -> tuple[list[tuple[CueSpan, Path]], list[str]]:
    """Each cue's bed trimmed to its span, at bed level (no ducking); a fade-in on the first cue and a fade-out
    on the last only. Returns (cues written, ids of cues with no usable music)."""
    written: list[tuple[CueSpan, Path]] = []
    missing: list[str] = []
    for span in spans:
        bed = cue_audio(project, span.id, span, project.story.music)
        if bed is None:
            missing.append(span.id)
            continue
        length = min(span.length, duration_of(bed))
        fades = []
        if span.first:
            fades.append(f"afade=t=in:st=0:d={min(FADE_IN_S, length):.3f}")
        if span.last:
            d = min(FADE_OUT_S, length)
            fades.append(f"afade=t=out:st={length - d:.3f}:d={d:.3f}")
        flt = ",".join(["aresample=%d" % RATE, f"atrim=0:{length:.4f}", "asetpts=PTS-STARTPTS", *fades])
        out = Path(dest) / f"{span.id}.wav"
        _atomic_out(out, lambda tmp: _ffmpeg(["-i", str(bed), "-af", flt, "-c:a", "pcm_s16le", str(tmp)]))
        written.append((span, out))
    return written, missing


SOUND_PLAN_ABSENT = "sound.yaml"                  # stands in `missing` for a story with no sound.yaml
SOUND_PLAN_BROKEN = "sound.yaml:problems"         # ... and for one that fails to load or has problems


@dataclass(frozen=True)
class SoundClip:
    kind: Literal["ambience", "effect"]
    cue: str
    start: float
    path: Path


def export_sound(project, timeline: Timeline, dest: Path) -> tuple[list[SoundClip], list[str]]:
    """Each placed ambience or effect as its own file, at its prepared level, trimmed and faded, not ducked."""
    from ..sound.mix import ambience_clips, effect_clips
    from ..sound.plan import load_plan, plan_problems
    try:
        plan = load_plan(project)
    except StoryError:
        return [], [SOUND_PLAN_BROKEN]
    if plan is None:
        return [], [SOUND_PLAN_ABSENT]
    if plan_problems(plan, project.storyboard()):
        return [], [SOUND_PLAN_BROKEN]
    dest = Path(dest)
    work = dest / ".work"
    work.mkdir(parents=True, exist_ok=True)
    amb, m1 = ambience_clips(project, timeline, plan, work)
    eff, m2 = effect_clips(project, timeline, plan)
    out: list[SoundClip] = []
    for kind, placed in [("ambience", p) for p in amb] + [("effect", p) for p in eff]:
        cue_id = placed.cue
        path = dest / f"{cue_id}.wav"
        write_placed(placed, timeline.total, path)
        out.append(SoundClip(kind, cue_id, placed.start, path))
    shutil.rmtree(work, ignore_errors=True)
    return out, m1 + m2
