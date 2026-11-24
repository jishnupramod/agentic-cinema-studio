"""JSON-in/JSON-out LLM take reviewer and prompt rewriter.

Types here describe the contract between filmkit and a "brain": something that
looks at a rendered take and returns a structured review, or looks at a run of
failed attempts and proposes a revised prompt/duration/end_frame. No LLM is
called from this module; `finalize_review` and `clamp_revision` are the pure
logic that turns a brain's raw reply into something the rest of filmkit can
trust, regardless of which brain produced it.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal, Protocol

from pydantic import BaseModel

from ..models import Shot, TakeOverrides, TakeRecord
from ..project import Project, atomic_write_text

CHECKS = ("identity", "cast", "action", "style", "artifacts", "continuity")

BrainErrorKind = Literal[
    "not_installed", "not_logged_in", "usage_limit", "timeout", "invalid_reply", "failed"
]


class Check(BaseModel):
    ok: bool
    note: str = ""


class Problem(BaseModel):
    severity: Literal["blocker", "minor"]
    what: str
    frames: list[str] = []


class Review(BaseModel):
    take_id: str
    shot_id: str
    verdict: Literal["pass", "fail"]
    checks: dict[str, Check]
    problems: list[Problem] = []
    summary: str = ""
    model: str | None = None
    prompt_version: str | None = None
    frames_shown: list[str] = []
    created: str | None = None

    @property
    def blockers(self) -> int:
        return sum(1 for p in self.problems if p.severity == "blocker")

    @property
    def minors(self) -> int:
        return sum(1 for p in self.problems if p.severity == "minor")


class Revision(BaseModel):
    prompt: str
    duration: float | None = None
    end_frame: str | None = None
    rationale: str = ""


class Attempt(BaseModel):
    take_id: str
    prompt: str
    overrides: TakeOverrides | None
    review: Review | None


class BrainError(Exception):
    def __init__(self, kind: BrainErrorKind, message: str) -> None:
        super().__init__(message)
        self.kind = kind
        self.message = message

    @property
    def unavailable(self) -> bool:
        return self.kind in {"not_installed", "not_logged_in", "usage_limit"}


class Brain(Protocol):
    name: str

    def review_keyframe(self, project: Project, shot: Shot, take: TakeRecord) -> Review: ...

    def review_video(self, project: Project, shot: Shot, take: TakeRecord) -> Review: ...

    def revise(self, project: Project, shot: Shot, kind: str, attempts: list["Attempt"]) -> Revision: ...


def finalize_review(
    raw: dict,
    *,
    shot_id: str,
    take_id: str,
    kind: str,
    model: str | None,
    prompt_version: str | None,
    frames_shown: list[str],
) -> Review:
    """Turn a brain's raw reply dict into a trustworthy Review.

    Fills in any missing check keys (from CHECKS) as ok, forces the continuity
    check to ok for keyframes (a single still frame has nothing to be
    continuous with), and recomputes the verdict from the problems list rather
    than trusting the model's own verdict: fail iff any problem is a blocker.
    If the model's verdict disagrees with the recomputed one, a note is
    appended to the summary.
    """
    raw_checks = raw.get("checks") or {}
    checks: dict[str, Check] = {}
    for name, value in raw_checks.items():
        checks[name] = value if isinstance(value, Check) else Check.model_validate(value)
    for name in CHECKS:
        checks.setdefault(name, Check(ok=True))

    if kind == "keyframe":
        existing = checks.get("continuity")
        checks["continuity"] = Check(ok=True, note=existing.note if existing else "")

    problems = [
        p if isinstance(p, Problem) else Problem.model_validate(p)
        for p in (raw.get("problems") or [])
    ]

    verdict: Literal["pass", "fail"] = "fail" if any(p.severity == "blocker" for p in problems) else "pass"

    summary = raw.get("summary") or ""
    raw_verdict = raw.get("verdict")
    if raw_verdict is not None and raw_verdict != verdict:
        summary = summary + f" [verdict corrected from {raw_verdict}]"

    return Review(
        take_id=take_id,
        shot_id=shot_id,
        verdict=verdict,
        checks=checks,
        problems=problems,
        summary=summary,
        model=model,
        prompt_version=prompt_version,
        frames_shown=list(frames_shown),
        created=datetime.now(timezone.utc).isoformat(),
    )


def _normalize(text: str) -> str:
    return " ".join(text.split()).lower()


def clamp_revision(
    rev: Revision,
    shot: Shot,
    kind: str,
    min_duration_s: float,
    tried: list[Attempt],
) -> TakeOverrides | None:
    """Apply the revision-limit rules and return overrides, or None if there is
    nothing new left to try.

    - prompt is stripped; an empty prompt is treated as "no new wording".
    - duration is dropped for keyframes, dropped unless it is shorter than the
      shot's duration, raised to min_duration_s if that would put it below the
      floor, and dropped again if raising it meets or exceeds the shot's
      duration.
    - end_frame survives only as "hold", only for video, and only when the
      shot doesn't already have one.
    - None is returned when the prompt is empty or repeats an earlier
      attempt's override prompt (case-insensitive, whitespace-normalised) and
      no structural field (duration/end_frame) survived either.
    """
    prompt = (rev.prompt or "").strip()

    duration = rev.duration
    if kind == "keyframe":
        duration = None
    elif duration is None or not (duration < shot.duration):
        duration = None
    else:
        if duration < min_duration_s:
            duration = min_duration_s
        if duration >= shot.duration:
            duration = None

    end_frame = rev.end_frame
    if not (end_frame == "hold" and kind == "video" and shot.end_frame is None):
        end_frame = None

    is_repeat = not prompt
    if not is_repeat:
        normalized = _normalize(prompt)
        for attempt in tried:
            if attempt.overrides and attempt.overrides.prompt and _normalize(attempt.overrides.prompt) == normalized:
                is_repeat = True
                break

    structural_survived = duration is not None or end_frame is not None
    if is_repeat and not structural_survived:
        return None

    return TakeOverrides(prompt=None if is_repeat else prompt, duration=duration, end_frame=end_frame)


def write_review(project: Project, review: Review) -> None:
    path = project.review_path(review.shot_id, review.take_id)
    atomic_write_text(path, review.model_dump_json(indent=2))


def read_review(project: Project, shot_id: str, take_id: str) -> Review | None:
    """The take's review, or None when there isn't a usable one.

    A file that cannot be read or parsed (truncated by a crash mid-write, edited by
    hand into something invalid) counts as absent: reviews are advisory, so the take
    is simply unreviewed and every command that walks the takes keeps working.
    """
    path = project.review_path(shot_id, take_id)
    if not path.exists():
        return None
    try:
        return Review.model_validate_json(path.read_text())
    except (OSError, ValueError):   # ValueError covers pydantic's ValidationError
        return None
