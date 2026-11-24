"""ThumbChecker: one headless `claude` call that looks at the kit's finished thumbnails and covers and says which are
weak. FakeThumbChecker is the deterministic, no-LLM stand-in."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

from filmkit.brain import BrainError
from filmkit.brain.frames import downsize
from filmkit.brain.runner import BrainCall, ClaudeRunner

THUMB_CHECK_SCHEMA: dict = {
    "type": "object", "additionalProperties": False, "required": ["images"],
    "properties": {"images": {"type": "array", "items": {
        "type": "object", "additionalProperties": False, "required": ["label", "verdict", "reason"],
        "properties": {"label": {"type": "string"}, "verdict": {"type": "string", "enum": ["pass", "weak"]},
                       "reason": {"type": "string"}}}}},
}

THUMB_CHECK_SYSTEM = (
    "You judge YouTube thumbnails and Shorts covers for a narrated illustrated story. Read every listed image with the "
    "Read tool (all in one parallel batch) before judging. An image is weak when it is soft or blurry, its subject is "
    "cut off or too small to read at thumbnail size, the hook text covers a face or the subject, or the hook has too "
    "little contrast with the picture. Otherwise it passes. Give each image a one-sentence reason. Reply only through "
    "the structured output."
)


@dataclass(frozen=True)
class ThumbVerdict:
    verdict: Literal["pass", "weak"]
    reason: str


class ThumbChecker(Protocol):
    name: str

    def check(self, story, items: list[tuple[str, Path, str]]) -> dict[str, ThumbVerdict]: ...


class ClaudeThumbChecker:
    name = "claude"

    def __init__(self, runner: ClaudeRunner, review_px: int, cache_dir: Path) -> None:
        # cache_dir holds the downsized review copies (the project's export/publish-work/.review), never the kit folder
        self.runner, self.review_px, self.cache_dir = runner, review_px, Path(cache_dir)

    def check(self, story, items: list[tuple[str, Path, str]]) -> dict[str, ThumbVerdict]:
        lines = []
        for label, image, hook in items:
            small = downsize(image, self.cache_dir, self.review_px)
            lines.append(f"{label} | hook: {hook} | {small}")
        reply = self.runner.ask("IMAGES\n" + "\n".join(lines), THUMB_CHECK_SCHEMA, THUMB_CHECK_SYSTEM,
                                BrainCall("thumb_check", "-", "-"))
        got = {r.get("label"): r for r in reply.get("images", []) if isinstance(r, dict)}
        missing = [label for label, _, _ in items if label not in got]
        if missing:
            raise BrainError("invalid_reply", f"the thumbnail check skipped: {', '.join(missing)}")
        return {label: ThumbVerdict("weak" if got[label].get("verdict") == "weak" else "pass",
                                    str(got[label].get("reason", "")).strip()) for label, _, _ in items}


class FakeThumbChecker:
    """Passes everything except labels in `weak` (always weak) and `weak_once` (weak the first time they are seen)."""

    name = "fake"

    def __init__(self, weak=(), weak_once=()) -> None:
        self.weak, self.weak_once = set(weak), set(weak_once)
        self.calls: list[list[str]] = []

    def check(self, story, items: list[tuple[str, Path, str]]) -> dict[str, ThumbVerdict]:
        self.calls.append([label for label, _, _ in items])
        out = {}
        for label, _, _ in items:
            if label in self.weak or label in self.weak_once:
                self.weak_once.discard(label)
                out[label] = ThumbVerdict("weak", f"{label} is soft")
            else:
                out[label] = ThumbVerdict("pass", "clear")
        return out
