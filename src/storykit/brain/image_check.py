"""ImageChecker: the brain looks at a drawn beat image against the cast sheets and reports blockers and
minors. The verdict is recomputed in code (fail iff any blocker). FakeImageChecker is the deterministic,
no-LLM stand-in."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, Protocol, get_args

from filmkit.brain.frames import downsize
from filmkit.brain.runner import BrainCall, ClaudeRunner

from ..models import Beat, CastEntry, ImageProblem, Move, Story


@dataclass
class ImageVerdict:
    verdict: Literal["pass", "fail"]
    problems: list[ImageProblem] = field(default_factory=list)
    prompt_rewrite: str = ""
    rationale: str = ""
    move_fix: str = ""


class ImageChecker(Protocol):
    name: str

    def check(self, story: Story, beat: Beat, image: Path, sheets: list[tuple[CastEntry, Path]],
              prompt_used: str) -> ImageVerdict: ...


CHECK_SCHEMA: dict = {
    "type": "object",
    "additionalProperties": False,
    "required": ["verdict", "problems", "prompt_rewrite", "rationale", "move_fix"],
    "properties": {
        "verdict": {"type": "string", "enum": ["pass", "fail"]},
        "problems": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["severity", "what"],
                "properties": {
                    "severity": {"type": "string", "enum": ["blocker", "minor"]},
                    "what": {"type": "string"},
                },
            },
        },
        "prompt_rewrite": {"type": "string"},
        "rationale": {"type": "string"},
        "move_fix": {"type": "string", "enum": [*get_args(Move), ""]},
    },
}

CHECK_SYSTEM = (
    "You check one drawn still image for a narrated still-image video against the beat it must show and the "
    "cast reference sheets. You will be given file paths to images. Read every listed image with the Read tool "
    "before judging. Read all listed images in one parallel batch of Read calls.\n\n"
    "Report a blocker when: the image does not show the beat's moment; a cast member is missing, "
    "unrecognisable against their sheet, duplicated, or an extra prominent person appears; anatomy is broken; "
    "there is garbled or unwanted text (unless the beat asks for text); the main subject is placed where the "
    "camera move will crop it (push_in: the far edge; pan_left/pan_right: the side the camera leaves; "
    "pan_up/pan_down likewise); or the art style differs from the story's style. Everything else is a minor.\n"
    "When there is any blocker, write prompt_rewrite: a full replacement prompt (style + scene) that fixes the "
    "blockers without changing the moment. Otherwise leave prompt_rewrite empty.\n"
    "If a blocker is only that the main subject sits where the camera move will crop it, set move_fix to a "
    "move that keeps it in frame (for example still, or the opposite pan); otherwise an empty string. Reply "
    "only through the structured output."
)


def _verdict(data: dict) -> ImageVerdict:
    problems = [ImageProblem(severity=p["severity"], what=str(p["what"])) for p in data.get("problems") or []]
    blocked = any(p.severity == "blocker" for p in problems)
    return ImageVerdict("fail" if blocked else "pass", problems,
                        str(data.get("prompt_rewrite") or "") if blocked else "",
                        str(data.get("rationale") or ""),
                        move if blocked and (move := str(data.get("move_fix") or "")) in get_args(Move) else "")


class ClaudeImageChecker:
    name = "claude"

    def __init__(self, runner: ClaudeRunner, review_px: int) -> None:
        self.runner = runner
        self.review_px = review_px

    def check(self, story: Story, beat: Beat, image: Path, sheets: list[tuple[CastEntry, Path]],
              prompt_used: str) -> ImageVerdict:
        cache = image.parent / ".review"
        take_path = downsize(image, cache, self.review_px)
        cast_lines = []
        for entry, sheet in sheets:
            small = downsize(sheet, cache / sheet.parent.name, self.review_px)
            cast_lines.append(f"- {entry.name} ({entry.kind}): sheet {small}")
        narration = " ".join(ln.text for ln in beat.lines) or "(no narration)"
        prompt = "\n\n".join([
            f"STORY\nTitle: {story.title}\nStyle: {story.style or '(none given)'}\nAspect: {story.aspect}",
            f"BEAT\nId: {beat.id}\nPicture: {beat.picture}\nMove: {beat.move}\nNarration: {narration}",
            "CAST\n" + ("\n".join(cast_lines) if cast_lines else "(none)"),
            f"TAKE IMAGE\n{take_path}",
            f"PROMPT USED\n{prompt_used}",
        ])
        call = BrainCall("image_check", beat.id, image.stem)
        verdict = _verdict(self.runner.ask(prompt, CHECK_SCHEMA, CHECK_SYSTEM, call))
        if verdict.move_fix == beat.move:
            verdict.move_fix = ""  # suggesting the move it already has resolves nothing
        return verdict


class FakeImageChecker:
    name = "fake"

    def __init__(self, fail_first: set[str] = frozenset()) -> None:
        self.fail_first = set(fail_first)
        self._seen: set[str] = set()

    def check(self, story: Story, beat: Beat, image: Path, sheets: list[tuple[CastEntry, Path]],
              prompt_used: str) -> ImageVerdict:
        first = beat.id not in self._seen
        self._seen.add(beat.id)
        if first and beat.id in self.fail_first:
            return ImageVerdict("fail", [ImageProblem(severity="blocker", what="injected failure")],
                                f"{prompt_used} (revised)", "injected failure")
        return ImageVerdict("pass", [], "", "")
