"""SheetPicker: the brain looks at the candidate reference sheets for one character or place and picks the one that
best matches its description, or says none does and writes a literal rewrite of the description. Shared by filmkit
(`acs film sheets draw`) and storykit (`acs story auto`). FakeSheetPicker is the deterministic, no-LLM stand-in."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

from .frames import downsize
from .runner import BrainCall, ClaudeRunner


@dataclass(frozen=True)
class SheetSubject:
    id: str
    kind: Literal["character", "place"]
    name: str
    description: str
    title: str        # the film's or story's title
    style: str        # the film's style preamble or the story's style


@dataclass
class SheetPick:
    take_id: str | None        # None = no candidate is acceptable
    reason: str
    description_rewrite: str = ""   # only when take_id is None: a literal rewrite that avoids the misreading


class SheetPicker(Protocol):
    name: str

    def pick(self, subject: SheetSubject, candidates: list[tuple[str, Path]]) -> SheetPick: ...


PICK_SCHEMA: dict = {
    "type": "object",
    "additionalProperties": False,
    "required": ["choice", "reason", "description_rewrite"],
    "properties": {
        "choice": {"type": "string"},
        "reason": {"type": "string"},
        "description_rewrite": {"type": "string"},
    },
}

PICK_SYSTEM = (
    "You judge reference sheets for an illustrated story or an animated film. You will be given file paths to "
    "candidate images. Read every listed image with the Read tool before judging; read all of them in one parallel "
    "batch of Read calls.\n\n"
    "Choose the candidate that best matches the description and the style. For a character that "
    "means clean front and three-quarter views plus a face on a plain background, the described looks and "
    "clothing, no text or labels, no extra people and sound anatomy. For a place it means a clear "
    "establishing view of what is described.\n"
    "Choose \"none\" only when every candidate misreads the description (for example draws a metaphor "
    "literally). Then write description_rewrite: a literal, visual rewrite of the description that an "
    "illustrator cannot misread (no metaphors or \"X-style\" comparisons). Describe only the subject's appearance "
    "(looks, clothing, colours; for a place, what is there): no views, layout, background, lighting or art style, "
    "because those are added separately. Otherwise leave it empty. "
    "Reply only through the structured output."
)


class ClaudeSheetPicker:
    name = "claude"

    def __init__(self, runner: ClaudeRunner, review_px: int) -> None:
        self.runner = runner
        self.review_px = review_px

    def pick(self, subject: SheetSubject, candidates: list[tuple[str, Path]]) -> SheetPick:
        if not candidates:
            raise ValueError("no candidate sheets to pick from")
        cache = candidates[0][1].parent / ".review"
        lines = [f"{tid}: {downsize(path, cache, self.review_px)}" for tid, path in candidates]
        prompt = "\n\n".join([
            f"PROJECT\nTitle: {subject.title}\nStyle: {subject.style or '(none given)'}",
            f"SUBJECT\nId: {subject.id}\nKind: {subject.kind}\nName: {subject.name}\n"
            f"Description: {subject.description}",
            "CANDIDATES\n" + "\n".join(lines),
        ])
        data = self.runner.ask(prompt, PICK_SCHEMA, PICK_SYSTEM, BrainCall("sheet_pick", subject.id, "-"))
        choice = str(data.get("choice") or "").strip()
        reason = str(data.get("reason") or "")
        if choice == "none":
            return SheetPick(None, reason, str(data.get("description_rewrite") or "").strip())
        if choice not in {tid for tid, _ in candidates}:
            return SheetPick(candidates[0][0], f"picker returned an unknown id: {choice}")
        return SheetPick(choice, reason)


class FakeSheetPicker:
    name = "fake"

    def __init__(self, none_first: set[str] = frozenset()) -> None:
        self.none_first = set(none_first)
        self._seen: set[str] = set()

    def pick(self, subject: SheetSubject, candidates: list[tuple[str, Path]]) -> SheetPick:
        first = subject.id not in self._seen
        self._seen.add(subject.id)
        if first and subject.id in self.none_first:
            return SheetPick(None, "fake none", subject.description + " (literal)")
        return SheetPick(candidates[0][0], "fake pick")
