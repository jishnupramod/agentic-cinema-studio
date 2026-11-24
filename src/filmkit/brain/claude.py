"""ClaudeBrain: builds the review/revise prompts and schemas sent through a
`ClaudeRunner` to a reviewer model, and turns its structured replies into
`Review` / `Revision` objects.

No LLM is called here directly — `ClaudeRunner.ask` does that. This module
only knows how to assemble prompt text (shot facts, style, characters,
location, downsized reference/keyframe images, sampled video frames, and
prior attempts) and how to turn the reply dict into the shared `Review` /
`Revision` types via `finalize_review`.
"""

from __future__ import annotations

import hashlib
from contextlib import contextmanager
from pathlib import Path

from pydantic import ValidationError

from ..media import MediaError
from ..models import BrainConfig, Shot, TakeRecord
from ..project import Project, ProjectError
from . import CHECKS, Attempt, BrainError, Review, Revision, finalize_review
from .frames import downsize, frame_label, sample_frames
from .runner import BrainCall, ClaudeRunner

_CHECK_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["ok", "note"],
    "properties": {
        "ok": {"type": "boolean"},
        "note": {"type": "string"},
    },
}

REVIEW_SCHEMA: dict = {
    "type": "object",
    "additionalProperties": False,
    "required": ["verdict", "checks", "problems", "summary"],
    "properties": {
        "verdict": {"type": "string", "enum": ["pass", "fail"]},
        "checks": {
            "type": "object",
            "additionalProperties": False,
            "required": list(CHECKS),
            "properties": {name: _CHECK_SCHEMA for name in CHECKS},
        },
        "problems": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["severity", "what", "frames"],
                "properties": {
                    "severity": {"type": "string", "enum": ["blocker", "minor"]},
                    "what": {"type": "string"},
                    "frames": {"type": "array", "items": {"type": "string"}},
                },
            },
        },
        "summary": {"type": "string"},
    },
}

REVISE_SCHEMA: dict = {
    "type": "object",
    "additionalProperties": False,
    "required": ["prompt", "rationale"],
    "properties": {
        "prompt": {"type": "string"},
        "rationale": {"type": "string"},
        "duration": {"type": "number"},
        "end_frame": {"type": "string", "enum": ["hold"]},
    },
}

REVIEW_SYSTEM = (
    "You are the continuity and quality reviewer for an animated film made with AI image and video models.\n"
    "You will be given file paths to images. Read every listed image with the Read tool before judging."
    " Read all listed images in one parallel batch of Read calls.\n"
    "Judge only what is visible. Be strict about identity, cast and artifacts, and practical about style.\n"
    "A \"blocker\" is anything that would make a filmmaker reject the take: a wrong, missing, duplicated or extra\n"
    "character; a character that no longer matches its reference; a place that clearly contradicts its location\n"
    "reference (a different building, layout or palette — a different camera angle or framing of the same place\n"
    "is fine); the requested action or expression not\n"
    "happening or not being held when the shot asks for it; text, watermarks, deformities, garbage, checkerboard\n"
    "patterns or objects that duplicate, pop in or vanish; a first frame that does not match the start keyframe\n"
    "or a last frame that does not match the requested end frame. Everything else worth mentioning is \"minor\".\n"
    "A brief natural blink is never a blocker. When a take was made with reworded text, judge it against what\n"
    "the shot asks for; the wording used for the take is context, not an extra requirement.\n"
    "When frames are given they are in time order and labelled with timestamps; cite the timestamps of the\n"
    "frames that show each problem. Reply only through the structured output."
)

REVISE_SYSTEM = (
    "You rewrite prompts for a local AI video pipeline after a take failed review. Facts about this pipeline:\n"
    "the video model runs with a 4-step distillation LoRA at cfg 1, so text steers motion only weakly and the\n"
    "model tends to relax held poses and expressions back to neutral; the first frame is fixed by an approved\n"
    "keyframe image. What works: describe one simple action; say explicitly what must NOT change (\"the door\n"
    "stays open\", \"she is the only person in the scene\", \"his arm stays raised\"); for a held pose or expression\n"
    "describe stillness and shorten the shot; never describe an action that lets the model open or close\n"
    "something that could reveal invented content. You may shorten the shot (never lengthen it) and, for video,\n"
    "set end_frame to \"hold\" so the clip must end on the same image it starts from — use that when the failure\n"
    "is a pose or expression drifting. For keyframes only the wording can change. Never repeat wording that was\n"
    "already tried. Do not mention style, character appearance or location: those are added automatically.\n"
    "Reply only through the structured output."
)


def _join(sections: list[str]) -> str:
    return "\n\n".join(s for s in sections if s)


@contextmanager
def _contained(what: str):
    """Report everything that can go wrong around a brain call as a `BrainError`.

    `ClaudeRunner` already raises `BrainError` for the call itself, but the work on
    either side of it — sampling frames, downsizing images, reading take sidecars,
    validating the reply — raises its own exception types, and a single unreadable
    take would otherwise abort a whole overnight run. Mapped this way, the director's
    existing policy applies instead: the take is left `unreviewed` and the run goes on.
    """
    try:
        yield
    except BrainError:
        raise
    except ValidationError as e:
        raise BrainError("invalid_reply", f"{what}: {e}") from e
    except (MediaError, ProjectError, OSError) as e:
        raise BrainError("failed", f"{what}: {e}") from e


def _cache_dir_for(project: Project, source: Path) -> Path:
    """Return the cache directory to downsize `source` into.

    Namespaced by `source`'s own parent directory (relative to the project
    root), so images that happen to share a file name — every shot's
    keyframe takes are named k001.png, k002.png, …, and character reference
    sheets commonly reuse names too — never collide on the same cached file.
    A source outside the project root falls back to a directory keyed by a
    short hash of its resolved parent path.
    """
    root = project.root.resolve()
    parent = source.resolve().parent
    try:
        rel = parent.relative_to(root)
    except ValueError:
        digest = hashlib.sha1(str(parent).encode()).hexdigest()[:8]
        rel = Path("_external") / digest
    return project.root / "brain" / "cache" / rel


class ClaudeBrain:
    """A `Brain` backed by a `ClaudeRunner` (a headless `claude` CLI call)."""

    name = "claude"
    PROMPT_VERSION = "review-4"

    def __init__(self, runner: ClaudeRunner, config: BrainConfig) -> None:
        self.runner = runner
        self.config = config

    # --- Brain protocol ----------------------------------------------------

    def review_keyframe(self, project: Project, shot: Shot, take: TakeRecord) -> Review:
        with _contained(f"review of keyframe {take.take_id}"):
            take_file = project.take_file(shot.id, take.take_id)
            take_path = downsize(take_file, _cache_dir_for(project, take_file), self.config.image_px)

            sections = [self._shot_section(shot, take, "keyframe"), self._style_section(project)]
            sections += self._optional_sections(project, shot)
            sections.append(f"TAKE IMAGE: {take_path}")
            sections.append(self._checks_line())

            prompt = _join(sections)
            call = BrainCall(kind="review", shot_id=shot.id, take_id=take.take_id)
            raw = self.runner.ask(prompt, REVIEW_SCHEMA, REVIEW_SYSTEM, call)
            return finalize_review(
                raw, shot_id=shot.id, take_id=take.take_id, kind="keyframe",
                model=self.config.model, prompt_version=self.PROMPT_VERSION, frames_shown=[],
            )

    def review_video(self, project: Project, shot: Shot, take: TakeRecord) -> Review:
        with _contained(f"review of video {take.take_id}"):
            video_path = project.take_file(shot.id, take.take_id)
            frames_out = project.frames_dir(shot.id, take.take_id)
            frame_paths = sample_frames(video_path, frames_out, self.config.frames_per_clip,
                                        self.config.image_px)
            labels = [frame_label(p) for p in frame_paths]

            sections = [self._shot_section(shot, take, "video"), self._style_section(project)]
            sections += self._optional_sections(project, shot)

            if take.source_keyframe:
                start_file = project.take_file(shot.id, take.source_keyframe)
                start_path = downsize(start_file, _cache_dir_for(project, start_file), self.config.image_px)
                sections.append(f"START KEYFRAME: {start_path}")
            if take.end_keyframe:
                end_file = project.take_file(shot.id, take.end_keyframe)
                end_path = downsize(end_file, _cache_dir_for(project, end_file), self.config.image_px)
                sections.append(f"END FRAME (the clip must end on this image): {end_path}")

            frame_lines = "\n".join(f"- {label}: {path}" for label, path in zip(labels, frame_paths))
            sections.append("FRAMES IN ORDER:\n" + frame_lines)
            sections.append(self._checks_line())

            prompt = _join(sections)
            call = BrainCall(kind="review", shot_id=shot.id, take_id=take.take_id)
            raw = self.runner.ask(prompt, REVIEW_SCHEMA, REVIEW_SYSTEM, call)
            return finalize_review(
                raw, shot_id=shot.id, take_id=take.take_id, kind="video",
                model=self.config.model, prompt_version=self.PROMPT_VERSION, frames_shown=labels,
            )

    def revise(self, project: Project, shot: Shot, kind: str, attempts: list[Attempt]) -> Revision:
        latest_take_id = attempts[-1].take_id if attempts else ""
        with _contained(f"revision after {kind} {latest_take_id}" if latest_take_id
                        else f"revision for {kind}"):
            sections = [
                self._shot_section_for_revise(shot),
                f"KIND: {kind}",
                self._attempts_section(attempts),
            ]
            prompt = _join(sections) + "\n\nWrite new wording for the next take."

            call = BrainCall(kind="revise", shot_id=shot.id, take_id=latest_take_id)
            raw = self.runner.ask(prompt, REVISE_SCHEMA, REVISE_SYSTEM, call)
            return Revision(**raw)

    # --- prompt section builders --------------------------------------------

    def _shot_section(self, shot: Shot, take: TakeRecord, kind: str) -> str:
        # The take's own duration, not the shot's: a revision may have shortened this
        # take, and the reviewer judges the clip in front of it, not the plan.
        duration = shot.duration
        if take.overrides and take.overrides.duration is not None:
            duration = take.overrides.duration
        lines = [
            "SHOT",
            f"id: {shot.id}",
            f"kind: {kind}",
            f"duration: {duration}",
            f"action: {shot.action}",
            f"camera: {shot.camera}",
        ]
        if shot.end_frame:
            lines.append(f"end_frame: {shot.end_frame}")
        if take.overrides and take.overrides.prompt:
            lines.append(f"Wording used for this take: {take.overrides.prompt}")
        return "\n".join(lines)

    def _shot_section_for_revise(self, shot: Shot) -> str:
        lines = [
            "SHOT",
            f"id: {shot.id}",
            f"duration: {shot.duration}",
            f"action: {shot.action}",
            f"camera: {shot.camera}",
        ]
        if shot.end_frame:
            lines.append(f"end_frame: {shot.end_frame}")
        return "\n".join(lines)

    def _style_section(self, project: Project) -> str:
        return f"STYLE\n{project.style.preamble}"

    def _optional_sections(self, project: Project, shot: Shot) -> list[str]:
        """CHARACTERS and LOCATION, each omitted when the shot has none.

        Shared by both review methods, which otherwise differ only in the
        sections that come before and after this pair.
        """
        sections = []
        chars = self._characters_section(project, shot)
        if chars:
            sections.append(chars)
        loc = self._location_section(project, shot)
        if loc:
            sections.append(loc)
        return sections

    def _characters_section(self, project: Project, shot: Shot) -> str | None:
        if not shot.characters:
            return None
        lines = ["CHARACTERS"]
        for cid in shot.characters:
            character = project.characters[cid]
            desc = character.description or character.tokens
            line = f'- {cid} "{character.name}": {desc}'
            refs = project.character_refs(cid)
            if refs:
                ref_source = refs[0]
                ref_path = downsize(ref_source, _cache_dir_for(project, ref_source), self.config.image_px)
                line += f" — reference image: {ref_path}"
            lines.append(line)
        return "\n".join(lines)

    def _location_section(self, project: Project, shot: Shot) -> str | None:
        if not shot.location:
            return None
        line = project.locations[shot.location].tokens
        refs = project.location_refs(shot.location)
        if refs:
            ref_path = downsize(refs[0], _cache_dir_for(project, refs[0]), self.config.image_px)
            line += f" — reference image: {ref_path}"
        return f"LOCATION\n{line}"

    def _checks_line(self) -> str:
        return "Checks to report: identity, cast, action, style, artifacts, continuity."

    def _attempts_section(self, attempts: list[Attempt]) -> str:
        blocks = ["ATTEMPTS SO FAR"]
        for attempt in attempts:
            blocks.append(self._attempt_block(attempt))
        return "\n".join(blocks)

    def _attempt_block(self, attempt: Attempt) -> str:
        lines = [f"- take {attempt.take_id}", f"  wording: {attempt.prompt}"]
        if attempt.overrides and not attempt.overrides.is_empty():
            parts = []
            if attempt.overrides.prompt:
                parts.append(f'prompt override "{attempt.overrides.prompt}"')
            if attempt.overrides.duration is not None:
                parts.append(f"duration {attempt.overrides.duration}")
            if attempt.overrides.end_frame is not None:
                parts.append(f"end_frame {attempt.overrides.end_frame}")
            lines.append("  overrides: " + ", ".join(parts))
        if attempt.review:
            for problem in attempt.review.problems:
                lines.append(f"  {problem.severity}: {problem.what}")
        return "\n".join(lines)
