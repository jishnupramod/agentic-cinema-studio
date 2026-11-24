from __future__ import annotations

from pathlib import Path

from .models import Shot
from .project import Project


def _join(parts: list[str]) -> str:
    return ". ".join(p.strip().rstrip(".") for p in parts if p and p.strip())


def keyframe_prompt(project: Project, shot: Shot, text: str | None = None) -> str:
    parts = [project.style.preamble]
    parts += [project.characters[c].tokens for c in shot.characters]
    if shot.location:
        parts.append(project.locations[shot.location].tokens)
    parts += [text] if text is not None else [shot.action, shot.camera]
    return _join(parts)


def motion_prompt(project: Project, shot: Shot, text: str | None = None) -> str:
    parts = [text] if text is not None else [shot.action, shot.camera]
    parts.append(project.style.reminder)
    return _join(parts)


def select_refs(project: Project, shot: Shot, max_refs: int) -> list[Path]:
    """Each character's first ref, then the location's, then the style's; then the rest in the same order."""
    chars = [project.character_refs(c) for c in shot.characters]
    style = project.style_refs()
    loc = project.location_refs(shot.location) if shot.location else []
    ordered: list[Path] = [refs[0] for refs in chars if refs]
    ordered += loc[:1] + style[:1]
    for refs in chars:
        ordered += refs[1:]
    ordered += loc[1:] + style[1:]
    return ordered[:max(0, max_refs)]
