"""The sound plan (sound.yaml): ambience cues over runs of beats and spot effects on beats; its checks against
the storyboard, the draft cap, picks, and where each cue sits on the timeline."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Literal, Union

import yaml
from pydantic import Field, ValidationError, field_validator

from filmkit.models import _Strict
from filmkit.project import atomic_write_text, file_lock

from ..models import Storyboard
from ..project import StoryError, StoryProject, _dump, _parse, _read_yaml
from ..timeline import Timeline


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
    first: str = Field(pattern=r"^b\d{3,}$")
    last: str = Field(pattern=r"^b\d{3,}$")


class EffectCue(_Cue):
    id: str = Field(pattern=r"^e\d{2,}$")
    beat: str = Field(pattern=r"^b\d{3,}$")
    at: float = Field(default=0.0, ge=0)
    seconds: float = Field(ge=1, le=10)


Cue = Union[AmbienceCue, EffectCue]


class SoundPlan(_Strict):
    ambience: list[AmbienceCue] = Field(default_factory=list)
    effects: list[EffectCue] = Field(default_factory=list)
    planned: list[str] | None = None       # the beats this plan has considered; None means every beat

    def cues(self) -> list[Cue]:
        return [*self.ambience, *self.effects]

    def cue(self, cue_id: str) -> Cue | None:
        return next((c for c in self.cues() if c.id == cue_id), None)


def kind_of(cue: Cue) -> Literal["ambience", "effect"]:
    return "ambience" if isinstance(cue, AmbienceCue) else "effect"


def plan_path(project: StoryProject) -> Path:
    return project.root / "sound.yaml"


def picks_path(project: StoryProject) -> Path:
    return project.root / "sound" / "picks.yaml"


def _field_problems(data) -> list[str]:
    out: list[str] = []
    if not isinstance(data, dict):
        return ["sound.yaml: expected a mapping with ambience: and effects:"]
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


def load_plan(project: StoryProject) -> SoundPlan | None:
    path = plan_path(project)
    if not path.is_file():
        return None
    data = _read_yaml(path)
    problems = _field_problems(data if data is not None else {})
    if problems:
        raise StoryError("\n".join(problems))
    return _parse(SoundPlan, data or {}, path)


def write_plan_if_absent(project: StoryProject, plan: SoundPlan) -> bool:
    path = plan_path(project)
    with file_lock(path):
        if path.exists():
            return False
        atomic_write_text(path, _dump(plan))
        return True


def save_plan(project: StoryProject, plan: SoundPlan, expect: bytes | None = None) -> None:
    """Write the plan; with `expect`, only if the file still holds those bytes (read before a long brain call)."""
    path = plan_path(project)
    with file_lock(path):
        if expect is not None and (path.read_bytes() if path.is_file() else None) != expect:
            raise StoryError(f"{path.name} changed while planning — run it again")
        atomic_write_text(path, _dump(plan))


def unplanned(plan: SoundPlan, board: Storyboard) -> list[str]:
    """Beats the plan hasn't considered yet (new material after a re-storyboard), in story order."""
    if plan.planned is None:
        return []
    seen = set(plan.planned)
    return [b.id for b in board.beats if b.id not in seen]


def load_picks(project: StoryProject) -> dict[str, str]:
    path = picks_path(project)
    if not path.is_file():
        return {}
    data = _read_yaml(path)
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise StoryError(f"invalid {path}: expected a mapping")
    return {str(k): str(v) for k, v in data.items()}


def set_pick(project: StoryProject, cue_id: str, take_id: str) -> None:
    picks = load_picks(project)
    picks[cue_id] = take_id
    atomic_write_text(picks_path(project), yaml.safe_dump(dict(sorted(picks.items())), sort_keys=False))


def _cue_problems(cue: Cue, index: dict[str, int], kinds: dict[str, str]) -> list[str]:
    if isinstance(cue, AmbienceCue):
        out = [f"sound.yaml: {cue.id}: unknown beat {b}" for b in (cue.first, cue.last) if b not in index]
        if not out and index[cue.first] > index[cue.last]:
            out.append(f"sound.yaml: {cue.id}: {cue.first} comes after {cue.last}")
        return out
    if cue.beat not in index:
        return [f"sound.yaml: {cue.id}: unknown beat {cue.beat}"]
    if kinds[cue.beat] != "image":
        return [f"sound.yaml: {cue.id}: {cue.beat} is a card; effects go on image beats"]
    return []


def plan_problems(plan: SoundPlan, board: Storyboard) -> list[str]:
    index = {b.id: n for n, b in enumerate(board.beats)}
    kinds = {b.id: b.kind for b in board.beats}
    out: list[str] = []
    seen: set[str] = set()
    for cue in plan.cues():
        if cue.id in seen:
            out.append(f"sound.yaml: duplicate id {cue.id}")
        seen.add(cue.id)
        out += _cue_problems(cue, index, kinds)
    ranges = sorted(((index[c.first], index[c.last], c.id) for c in plan.ambience
                     if c.first in index and c.last in index and index[c.first] <= index[c.last]))
    for (a0, a1, aid), (b0, _b1, bid) in zip(ranges, ranges[1:]):
        if b0 <= a1:
            out.append(f"sound.yaml: {bid} overlaps {aid}")
    return out


STALE_PLAN_HINT = "(if the storyboard changed, delete sound.yaml to have it drafted again)"


def problems_message(problems: list[str]) -> str:
    """The problems as shown to the user; unknown beats usually mean a re-board, so say how to recover."""
    lines = list(problems)
    if any("unknown beat" in x for x in problems):
        lines.append(STALE_PLAN_HINT)
    return "\n".join(lines)


def effect_cap(board: Storyboard) -> int:
    return max(1, math.ceil(sum(1 for b in board.beats if b.kind == "image") / 4))


def tidy_draft(plan: SoundPlan, board: Storyboard) -> tuple[SoundPlan, list[str]]:
    """A brain draft made valid: entries with a problem are dropped (an overlapping range loses to the earlier
    one), and effects beyond the cap are dropped, keeping the earliest. Returns the plan and a note per drop."""
    index = {b.id: n for n, b in enumerate(board.beats)}
    kinds = {b.id: b.kind for b in board.beats}
    notes: list[str] = []
    seen: set[str] = set()
    ambience: list[AmbienceCue] = []
    for cue in sorted(plan.ambience, key=lambda c: index.get(c.first, 10 ** 9)):
        problems = _cue_problems(cue, index, kinds)
        if not problems and any(index[cue.first] <= index[k.last] and index[k.first] <= index[cue.last]
                                for k in ambience):
            problems = [f"{cue.id} overlaps an earlier ambience"]
        if not problems and cue.id in seen:
            problems = [f"duplicate id {cue.id}"]
        if problems:
            notes.append(f"dropped {cue.id}: {'; '.join(problems)}")
            continue
        seen.add(cue.id)
        ambience.append(cue)
    effects: list[EffectCue] = []
    for cue in sorted(plan.effects, key=lambda c: (index.get(c.beat, 10 ** 9), c.at)):
        problems = _cue_problems(cue, index, kinds) + ([f"duplicate id {cue.id}"] if cue.id in seen else [])
        if problems:
            notes.append(f"dropped {cue.id}: {'; '.join(problems)}")
            continue
        seen.add(cue.id)
        effects.append(cue)
    cap = effect_cap(board)
    for cue in effects[cap:]:
        notes.append(f"dropped {cue.id}: over the cap of {cap} effects for this story")
    return SoundPlan(ambience=ambience, effects=effects[:cap]), notes


def _next_number(ids: list[str]) -> int:
    return max((int(i[1:]) for i in ids), default=0) + 1


def merge_new_cues(plan: SoundPlan, new: SoundPlan, board: Storyboard) -> tuple[SoundPlan, list[str]]:
    """Cues drafted for new beats added to a plan: the existing cues stay as they are; new ones get the next free
    ids and are dropped when invalid, overlapping an ambience already there, or over the effect cap."""
    index = {b.id: n for n, b in enumerate(board.beats)}
    kinds = {b.id: b.kind for b in board.beats}
    notes: list[str] = []
    ambience, effects = list(plan.ambience), list(plan.effects)
    na, ne = _next_number([c.id for c in ambience]), _next_number([c.id for c in effects])
    for cue in sorted(new.ambience, key=lambda c: index.get(c.first, 10 ** 9)):
        problems = _cue_problems(cue, index, kinds)
        if not problems and any(index[cue.first] <= index[k.last] and index[k.first] <= index[cue.last]
                                for k in ambience if k.first in index and k.last in index):
            problems = ["overlaps an ambience already planned"]
        if problems:
            notes.append(f"dropped new {cue.id}: {'; '.join(problems)}")
            continue
        ambience.append(cue.model_copy(update={"id": f"a{na:02d}"}))
        na += 1
    cap = effect_cap(board)
    for cue in sorted(new.effects, key=lambda c: (index.get(c.beat, 10 ** 9), c.at)):
        problems = _cue_problems(cue, index, kinds)
        if not problems and len(effects) >= cap:
            problems = [f"over the cap of {cap} effects for this story"]
        if problems:
            notes.append(f"dropped new {cue.id}: {'; '.join(problems)}")
            continue
        effects.append(cue.model_copy(update={"id": f"e{ne:02d}"}))
        ne += 1
    return SoundPlan(ambience=ambience, effects=effects, planned=[b.id for b in board.beats]), notes


def ambience_window(timeline: Timeline, cue: AmbienceCue) -> tuple[float, float] | None:
    by_id = {pb.beat.id: pb for pb in timeline.beats}
    if cue.first not in by_id or cue.last not in by_id:
        return None
    return by_id[cue.first].start, by_id[cue.last].end


def effect_time(timeline: Timeline, cue: EffectCue) -> float | None:
    pb = next((x for x in timeline.beats if x.beat.id == cue.beat), None)
    if pb is None:
        return None
    return pb.start + min(cue.at, max(0.0, pb.end - pb.start - 0.05))
