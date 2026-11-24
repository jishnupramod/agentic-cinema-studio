"""The film's ambience and effects for the Resolve export: each placed clip written to export/sound/<cue>.wav at its
prepared level (not ducked), trimmed, looped and faded as the preview plays it, cut at the end of the film."""
from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from ..project import Project
from ..timeline import FilmTimeline


@dataclass(frozen=True)
class SoundClip:
    kind: Literal["ambience", "effect"]
    cue: str
    start: float
    path: Path


@dataclass
class SoundExport:
    clips: list[SoundClip] = field(default_factory=list)
    left_out: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def export_sound(project: Project, timeline: FilmTimeline) -> SoundExport:
    # Lazy imports: export modules reach for filmkit.sound/audio only inside functions (circular-import rule).
    from ..audio.mix import write_placed
    from ..sound.mix import layout_sound, load_for_mix

    dest = project.root / "export" / "sound"
    shutil.rmtree(dest, ignore_errors=True)
    plan, note = load_for_mix(project)
    if note:
        return SoundExport(notes=[note])
    work = dest / ".work"
    lay = layout_sound(project, timeline, plan, work)
    out = SoundExport(left_out=lay.left_out, notes=lay.notes)
    for kind, placed in [("ambience", c) for c in lay.ambience] + [("effect", c) for c in lay.effects]:
        path = dest / f"{placed.cue}.wav"
        write_placed(placed, timeline.total, path)
        out.clips.append(SoundClip(kind, placed.cue, placed.start, path))
    shutil.rmtree(work, ignore_errors=True)
    return out
