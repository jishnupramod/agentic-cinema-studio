from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml
from pydantic import Field, ValidationError, field_validator, model_validator

from filmkit.models import _Strict
from filmkit.project import atomic_write_text, file_lock

from ..project import StoryError, StoryProject, _dump, _parse, _read_yaml
from ..timeline import Timeline, build_timeline

_NOTES = ("C", "C#", "Db", "D", "D#", "Eb", "E", "F", "F#", "Gb", "G", "G#", "Ab", "A", "A#", "Bb", "B")
KEYS: tuple[str, ...] = (tuple(f"{n} major" for n in _NOTES) + tuple(f"{n} minor" for n in _NOTES))
CROSS_S = 2.0  # the equal-power crossfade at a chapter boundary, centred on it
FIT_SLACK_S = 0.02  # duration readings are to the centisecond


class MusicCue(_Strict):
    id: str = Field(pattern=r"^c\d{2,}$")
    chapter: str = ""
    tags: str = Field(min_length=1)
    bpm: int = Field(ge=40, le=200)
    key: str

    @field_validator("key")
    @classmethod
    def _check_key(cls, key: str) -> str:  # a field check, so it is reported alongside the others
        if key not in KEYS:
            raise ValueError(f"key must be one of: {', '.join(KEYS)}")
        return key


class MusicPlan(_Strict):
    cues: list[MusicCue]

    @model_validator(mode="after")
    def _unique(self) -> "MusicPlan":
        ids = [c.id for c in self.cues]
        dupes = sorted({i for i in ids if ids.count(i) > 1})
        if dupes:
            raise ValueError(f"duplicate cue ids: {', '.join(dupes)}")
        return self


@dataclass(frozen=True)
class CueSpan:
    """A cue's place on the timeline. `first`/`last` say whether a neighbouring cue crossfades in before it or
    after it; a span on its own (the defaults) has neither."""
    id: str
    chapter: str
    start: float
    end: float
    first: bool = True
    last: bool = True

    @property
    def length(self) -> float:
        return self.end - self.start


def bed_need(span: CueSpan) -> float:
    """Seconds of bed the mix plays for this cue: its span, plus half the crossfade before it (unless it is the
    first cue) and half the crossfade after it (unless it is the last)."""
    return span.length + (0.0 if span.first else CROSS_S / 2) + (0.0 if span.last else CROSS_S / 2)


def covers(seconds: float | None, span: CueSpan) -> bool:
    """True when a bed of `seconds` is long enough for everything the mix plays of this cue."""
    return seconds is not None and seconds >= bed_need(span) - FIT_SLACK_S


def cue_spans(timeline: Timeline) -> list[CueSpan]:
    """One span per chapter. The first chapter card joins everything before it (c01); each later
    chapter card starts a new cue. With no chapter cards the whole timeline is c01."""
    starts: list[tuple[float, str]] = [(0.0, "")]
    seen_chapter = False
    for pb in timeline.beats:
        card = pb.beat.card
        if pb.beat.kind == "card" and card is not None and card.type == "chapter":
            if not seen_chapter:
                starts[0] = (0.0, card.title)
                seen_chapter = True
            else:
                starts.append((pb.start, card.title))
    spans = []
    for i, (start, chapter) in enumerate(starts):
        end = starts[i + 1][0] if i + 1 < len(starts) else timeline.total
        spans.append(CueSpan(f"c{i + 1:02d}", chapter, start, end, first=i == 0, last=i == len(starts) - 1))
    return spans


def voiced_spans(project: StoryProject) -> list[CueSpan]:
    """The cue spans once every line has a picked voice take (images may still be missing)."""
    board = project.storyboard()
    if board is None:
        raise StoryError("no storyboard — run acs story board")
    missing = [f"{b.id} line {n}" for b in board.beats for n, ln in enumerate(b.lines, 1) if not ln.take]
    if missing:
        raise StoryError("lines without a voice take: " + ", ".join(missing))
    return cue_spans(build_timeline(project, allow_missing=True))


def plan_path(project: StoryProject) -> Path:
    return project.root / "music.yaml"


def picks_path(project: StoryProject) -> Path:
    return project.root / "music" / "picks.yaml"


def _cue_problems(data) -> list[str]:
    """Every problem with every cue of a parsed music.yaml, named by cue id: 'music.yaml: c02: bpm: ...'."""
    cues = data.get("cues") if isinstance(data, dict) else None
    if not isinstance(cues, list):
        return []
    out: list[str] = []
    for n, raw in enumerate(cues, 1):
        cid = raw.get("id") if isinstance(raw, dict) else None
        label = cid if isinstance(cid, str) and cid else f"cue {n}"
        try:
            MusicCue.model_validate(raw)
        except ValidationError as e:
            for err in e.errors():
                where = ".".join(str(x) for x in err["loc"])
                msg = err["msg"].removeprefix("Value error, ")
                out.append(f"music.yaml: {label}: {where + ': ' if where else ''}{msg}")
    return out


def load_plan(project: StoryProject) -> MusicPlan | None:
    path = plan_path(project)
    if not path.is_file():
        return None
    data = _read_yaml(path)
    problems = _cue_problems(data)
    if problems:
        raise StoryError("\n".join(problems))
    return _parse(MusicPlan, data, path)


def write_plan_if_absent(project: StoryProject, plan: MusicPlan) -> bool:
    path = plan_path(project)
    with file_lock(path):
        if path.exists():
            return False
        atomic_write_text(path, _dump(plan))
        return True


def save_plan(project: StoryProject, plan: MusicPlan, expect: bytes | None = None) -> None:
    """Write the plan; with `expect`, only if the file still holds those bytes (read before a long brain call)."""
    path = plan_path(project)
    with file_lock(path):
        if expect is not None and (path.read_bytes() if path.is_file() else None) != expect:
            raise StoryError(f"{path.name} changed while planning — run it again")
        atomic_write_text(path, _dump(plan))


def missing_spans(plan: MusicPlan, spans: list[CueSpan]) -> list[CueSpan]:
    """The chapters with no cue yet (new chapters after a re-storyboard)."""
    have = {c.id for c in plan.cues}
    return [s for s in spans if s.id not in have]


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


def plan_problems(plan: MusicPlan, spans: list[CueSpan]) -> list[str]:
    have = {c.id for c in plan.cues}
    known = {s.id for s in spans}
    out = [f"music.yaml: no cue for {s.id} ({s.chapter})" for s in spans if s.id not in have]
    out += [f"music.yaml: cue {c.id} has no chapter in the story" for c in plan.cues if c.id not in known]
    return out
