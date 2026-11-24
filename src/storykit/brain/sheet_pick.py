"""storykit's view of the shared sheet picker (`filmkit.brain.sheet_pick`): the same picker, called with a story and
a cast entry. `acs story auto` is the only caller."""

from __future__ import annotations

from pathlib import Path
from typing import Protocol

from filmkit.brain.runner import ClaudeRunner
from filmkit.brain.sheet_pick import PICK_SCHEMA, PICK_SYSTEM, SheetPick, SheetSubject
from filmkit.brain.sheet_pick import ClaudeSheetPicker as _ClaudePicker
from filmkit.brain.sheet_pick import FakeSheetPicker as _FakePicker

from ..models import CastEntry, Story

__all__ = ["PICK_SCHEMA", "PICK_SYSTEM", "SheetPick", "SheetPicker", "ClaudeSheetPicker", "FakeSheetPicker",
           "subject"]


def subject(story: Story, cid: str, entry: CastEntry) -> SheetSubject:
    return SheetSubject(id=cid, kind="place" if entry.kind == "place" else "character", name=entry.name,
                        description=entry.description, title=story.title, style=story.style or "")


class SheetPicker(Protocol):
    name: str

    def pick(self, story: Story, cid: str, entry: CastEntry,
             candidates: list[tuple[str, Path]]) -> SheetPick: ...


class ClaudeSheetPicker:
    name = "claude"

    def __init__(self, runner: ClaudeRunner, review_px: int) -> None:
        self._picker = _ClaudePicker(runner, review_px)
        self.runner = runner
        self.review_px = review_px

    def pick(self, story: Story, cid: str, entry: CastEntry, candidates: list[tuple[str, Path]]) -> SheetPick:
        return self._picker.pick(subject(story, cid, entry), candidates)


class FakeSheetPicker:
    name = "fake"

    def __init__(self, none_first: set[str] = frozenset()) -> None:
        self._picker = _FakePicker(none_first)

    @property
    def none_first(self) -> set[str]:
        return self._picker.none_first

    @none_first.setter
    def none_first(self, value: set[str]) -> None:
        self._picker.none_first = value

    def pick(self, story: Story, cid: str, entry: CastEntry, candidates: list[tuple[str, Path]]) -> SheetPick:
        return self._picker.pick(subject(story, cid, entry), candidates)
