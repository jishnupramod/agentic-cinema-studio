"""The film's sound plan (sound.yaml): ambience over runs of shots and effects timed inside shots; its checks
against the shot list, the picks, the watched-shot bookkeeping, mistimed effects and timeline placement."""
from __future__ import annotations

from pathlib import Path
from typing import Literal, Union

import yaml
from pydantic import Field, ValidationError, field_validator

from ..models import Shot, _Strict
from ..project import Project, ProjectError, atomic_write_text, file_lock
from ..timeline import FilmTimeline

_SHOT = r"^[A-Za-z0-9_-]+$"
STALE_PLAN_HINT = ("(if the shot list changed, fix or delete these entries; delete sound.yaml to have it drafted "
                   "again)")

Kind = Literal["ambience", "effect"]


class _Cue(_Strict):
    prompt: str = Field(min_length=1)

    @field_validator("prompt")
    @classmethod
    def _text(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("prompt is empty")
        return v.strip()


class AmbienceCue(_Cue):
    id: str = Field(pattern=r"^a\d{2,}$")
    first: str = Field(pattern=_SHOT)
    last: str = Field(pattern=_SHOT)


class EffectCue(_Cue):
    id: str = Field(pattern=r"^e\d{2,}$")
    shot: str = Field(pattern=_SHOT)
    video: str | None = Field(default=None, pattern=r"^v\d{3,}$")
    at: float = Field(default=0.0, ge=0)
    seconds: float = Field(ge=1, le=10)


Cue = Union[AmbienceCue, EffectCue]


class SoundPlan(_Strict):
    ambience: list[AmbienceCue] = Field(default_factory=list)
    effects: list[EffectCue] = Field(default_factory=list)

    def cues(self) -> list[Cue]:
        return [*self.ambience, *self.effects]

    def cue(self, cue_id: str) -> Cue | None:
        return next((c for c in self.cues() if c.id == cue_id), None)


def kind_of(cue: Cue) -> Kind:
    return "ambience" if isinstance(cue, AmbienceCue) else "effect"


def plan_path(project: Project) -> Path:
    return project.root / "sound.yaml"


def picks_path(project: Project) -> Path:
    return project.root / "sound" / "picks.yaml"


def watched_path(project: Project) -> Path:
    return project.root / "sound" / "watched.yaml"


def _read(path: Path):
    try:
        return yaml.safe_load(path.read_text())
    except yaml.YAMLError as e:
        raise ProjectError(f"invalid YAML in {path}: {e}") from e


def _field_problems(data) -> list[str]:
    out: list[str] = []
    if not isinstance(data, dict):
        return ["sound.yaml: expected a mapping with ambience: and effects:"]
    out += [f"sound.yaml: unknown key '{k}' (expected ambience: and effects:)"
            for k in data if k not in ("ambience", "effects")]
    for key, model in (("ambience", AmbienceCue), ("effects", EffectCue)):
        items = data.get(key) or []
        if not isinstance(items, list):
            out.append(f"sound.yaml: {key}: expected a list")
            continue
        for n, raw in enumerate(items, 1):
            cid = raw.get("id") if isinstance(raw, dict) else None
            label = cid if isinstance(cid, str) and cid else f"{key} {n}"
            try:
                model.model_validate(raw)
            except ValidationError as e:
                for err in e.errors():
                    where = ".".join(str(x) for x in err["loc"])
                    msg = err["msg"].removeprefix("Value error, ")
                    out.append(f"sound.yaml: {label}: {where + ': ' if where else ''}{msg}")
    return out


def load_plan(project: Project) -> SoundPlan | None:
    path = plan_path(project)
    if not path.is_file():
        return None
    data = _read(path)
    problems = _field_problems(data if data is not None else {})
    if problems:
        raise ProjectError("\n".join(problems))
    try:
        return SoundPlan.model_validate(data or {})
    except ValidationError as e:
        raise ProjectError(f"invalid {path}: {e}") from e


def write_plan_locked(project: Project, plan: SoundPlan) -> None:
    """Write sound.yaml; the caller holds `file_lock(plan_path(project))`."""
    atomic_write_text(plan_path(project), yaml.safe_dump(plan.model_dump(mode="json", exclude_none=True),
                                                         sort_keys=False, allow_unicode=True))


def write_plan(project: Project, plan: SoundPlan) -> None:
    with file_lock(plan_path(project)):
        write_plan_locked(project, plan)


def _mapping(path: Path) -> dict[str, str]:
    if not path.is_file():
        return {}
    data = _read(path)
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise ProjectError(f"invalid {path}: expected a mapping")
    return {str(k): str(v) for k, v in data.items()}


def _write_mapping(path: Path, data: dict[str, str]) -> None:
    atomic_write_text(path, yaml.safe_dump(dict(sorted(data.items())), sort_keys=False))


def load_picks(project: Project) -> dict[str, str]:
    return _mapping(picks_path(project))


def set_pick(project: Project, cue_id: str, take_id: str) -> None:
    picks = load_picks(project)
    picks[cue_id] = take_id
    _write_mapping(picks_path(project), picks)


def load_watched(project: Project) -> dict[str, str]:
    return _mapping(watched_path(project))


def set_watched(project: Project, updates: dict[str, str]) -> None:
    watched = load_watched(project)
    watched.update(updates)
    _write_mapping(watched_path(project), watched)


def _cue_problems(cue: Cue, index: dict[str, int]) -> list[str]:
    if isinstance(cue, AmbienceCue):
        out = [f"sound.yaml: {cue.id}: unknown shot {s}" for s in dict.fromkeys((cue.first, cue.last))
               if s not in index]
        if not out and index[cue.first] > index[cue.last]:
            out.append(f"sound.yaml: {cue.id}: {cue.first} comes after {cue.last}")
        return out
    return [] if cue.shot in index else [f"sound.yaml: {cue.id}: unknown shot {cue.shot}"]


def plan_problems(plan: SoundPlan, project: Project) -> list[str]:
    index = {s.id: n for n, s in enumerate(project.shots)}
    out: list[str] = []
    seen: set[str] = set()
    for cue in plan.cues():
        if cue.id in seen:
            out.append(f"sound.yaml: duplicate id {cue.id}")
        seen.add(cue.id)
        out += _cue_problems(cue, index)
    ranges = sorted((index[c.first], index[c.last], c.id) for c in plan.ambience
                    if c.first in index and c.last in index and index[c.first] <= index[c.last])
    for (a0, a1, aid), (b0, _b1, bid) in zip(ranges, ranges[1:]):
        if b0 <= a1:
            out.append(f"sound.yaml: {bid} overlaps {aid}")
    return out


def problems_message(problems: list[str]) -> str:
    lines = list(problems)
    if any("unknown shot" in x for x in problems):
        lines.append(STALE_PLAN_HINT)
    return "\n".join(lines)


def needs_watching(project: Project) -> list[Shot]:
    watched = load_watched(project)
    return [s for s in project.shots if s.approved.video and watched.get(s.id) != s.approved.video]


def mistimed(plan: SoundPlan, project: Project) -> dict[str, tuple[str, str | None]]:
    """Effects timed against a video the shot no longer uses: id -> (timed against, now approved or None)."""
    approved = {s.id: s.approved.video for s in project.shots}
    return {c.id: (c.video, approved[c.shot]) for c in plan.effects
            if c.video and c.shot in approved and approved[c.shot] != c.video}


def mistimed_message(cue_id: str, shot_id: str, old: str, new: str | None) -> str:
    if new is None:
        return (f"{cue_id}: timed against {old}, {shot_id} has no approved video now — delete it, or keep it and "
                f"plan again once the shot has a video")
    return f"{cue_id}: timed against {old}, {shot_id} now uses {new} — delete it, or set video: {new} to keep it"


def ambience_window(timeline: FilmTimeline, cue: AmbienceCue) -> tuple[float, float] | None:
    a, b = timeline.span(cue.first), timeline.span(cue.last)
    return None if a is None or b is None else (a.start, b.end)


def effect_time(timeline: FilmTimeline, cue: EffectCue) -> float | None:
    s = timeline.span(cue.shot)
    return None if s is None else s.start + min(cue.at, max(0.0, s.length - 0.05))
