"""Which voice licences a story's finished work depends on: the engines behind its picked line takes and its
approved voices. Read-only; an engine string that doesn't parse is skipped, never an error."""
from __future__ import annotations

from filmkit.audio.engines import Licence, engine_licence
from filmkit.audio.voices import list_auditions_at, load_voice_at
from filmkit.project import ProjectError

from .models import LineTake
from .project import StoryProject


def _licence(engine: str | None) -> Licence | None:
    try:
        return engine_licence(engine) if engine else None
    except ValueError:
        return None


def voice_licences(project: StoryProject) -> list[Licence]:
    """The distinct non-commercial licences (noncommercial first, then unknown) of every engine that made a
    picked line take or an approved audition."""
    engines: list[str] = []
    board = project.storyboard()
    for beat in (board.beats if board else []):
        for n, line in enumerate(beat.lines, 1):
            if not line.take:
                continue
            take = next((t for t in project.records(project.line_dir(beat.id, n), LineTake)
                         if t.take_id == line.take), None)
            if take is not None:
                engines.append(take.engine)
    cast = project.root / "cast"
    for vdir in sorted(p.parent for p in cast.glob("*/voice/voice.yaml")) if cast.is_dir() else []:
        try:
            spec = load_voice_at(vdir)
            if spec is not None and spec.approved:
                engines += [a.engine for a in list_auditions_at(vdir) if a.audition_id == spec.approved]
        except (ProjectError, ValueError, OSError):
            continue
    found: dict[str, Licence] = {}
    for e in engines:
        lic = _licence(e)
        if lic is not None and lic.kind != "commercial":
            found.setdefault(lic.text, lic)
    return sorted(found.values(), key=lambda l: l.kind != "noncommercial")
