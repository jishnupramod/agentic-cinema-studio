"""A no-LLM stand-in for Brain, used by tests.

FakeBrain never calls a model. It replays scripted raw review dicts and
revision dicts through the real `finalize_review` logic (so verdict
recomputation, missing-check fill-in, and the keyframe continuity override are
exercised exactly as they would be against a real brain), and can be told to
raise a given BrainError from a given call onward.
"""

from __future__ import annotations

from ..models import Shot, TakeRecord
from ..project import Project
from . import Attempt, BrainError, Review, Revision, finalize_review


class FakeBrain:
    name = "fake"

    def __init__(
        self,
        reviews: dict[str, list[dict]] | None = None,
        revisions: list[dict] | None = None,
        error: BrainError | None = None,
        error_after: int | None = None,
    ) -> None:
        self._reviews: dict[str, list[dict]] = {key: list(queue) for key, queue in (reviews or {}).items()}
        self._revisions: list[dict] = list(revisions) if revisions else []
        self._error = error
        self._error_after = error_after
        self._default_revision_n = 0
        self.calls: list[tuple[str, str, str]] = []

    def _record(self, method: str, shot_id: str, take_id: str) -> None:
        call_number = len(self.calls)
        self.calls.append((method, shot_id, take_id))
        if self._error is not None and self._error_after is not None and call_number >= self._error_after:
            raise self._error

    def _pop_review(self, key: str) -> dict:
        queue = self._reviews.get(key)
        if queue:
            return queue.pop(0)
        return {}  # default: a pass with no problems

    def review_keyframe(self, project: Project, shot: Shot, take: TakeRecord) -> Review:
        self._record("review_keyframe", shot.id, take.take_id)
        raw = self._pop_review(f"{shot.id}/keyframe")
        return finalize_review(
            raw, shot_id=shot.id, take_id=take.take_id, kind="keyframe",
            model=self.name, prompt_version=None, frames_shown=[],
        )

    def review_video(self, project: Project, shot: Shot, take: TakeRecord) -> Review:
        self._record("review_video", shot.id, take.take_id)
        raw = self._pop_review(f"{shot.id}/video")
        return finalize_review(
            raw, shot_id=shot.id, take_id=take.take_id, kind="video",
            model=self.name, prompt_version=None, frames_shown=[],
        )

    def revise(self, project: Project, shot: Shot, kind: str, attempts: list[Attempt]) -> Revision:
        take_id = attempts[-1].take_id if attempts else ""
        self._record("revise", shot.id, take_id)
        if self._revisions:
            raw = self._revisions.pop(0)
        else:
            self._default_revision_n += 1
            raw = {"prompt": f"retry {self._default_revision_n}", "rationale": "fake"}
        return Revision(**raw)
