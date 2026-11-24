"""Draft types, drafting context, the `Drafter` protocol, and the pure,
code-enforced checks that clean and police a draft before anything is
written.

Nothing here calls an LLM or writes a file: a `Drafter` (real or fake)
produces an `Outline` / `BreakdownDraft`, and `check_outline` / `check_shots`
/ `split_whole` turn whatever it produced into something the rest of the
pipeline can trust — ids resolved against the bible, durations and limits
enforced in code, never assumed from the model's output.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Literal, Protocol, runtime_checkable

from pydantic import BaseModel

from ..models import Character, Location

_ID_RUN_RE = re.compile(r"[^a-z0-9]+")


def normalize_id(text: str) -> str:
    """Lowercase, collapse runs of non `[a-z0-9]` characters to `_`, strip
    leading/trailing `_`. Raise `ValueError` if nothing is left."""
    normalized = _ID_RUN_RE.sub("_", text.lower()).strip("_")
    if not normalized:
        raise ValueError(f"cannot derive an id from {text!r}")
    return normalized


class SceneDraft(BaseModel):
    id: str
    heading: str = ""
    summary: str = ""
    characters: list[str] = []
    location: str | None = None
    script_span: tuple[int, int]


class ShotDraft(BaseModel):
    scene: str
    duration: float
    characters: list[str] = []
    location: str | None = None
    action: str
    camera: str = ""
    dialogue: str | None = None
    start_from: Literal["keyframe", "previous_shot"] = "keyframe"
    end_frame: str | None = None
    why: str = ""


class CharacterDraft(BaseModel):
    id: str
    name: str
    description: str = ""
    tokens: str


class LocationDraft(BaseModel):
    id: str
    name: str
    tokens: str


class StyleDraft(BaseModel):
    preamble: str
    reminder: str = ""


class Outline(BaseModel):
    scenes: list[SceneDraft]
    characters: list[CharacterDraft] = []
    locations: list[LocationDraft] = []
    style: StyleDraft | None = None


class BreakdownDraft(Outline):
    shots: list[ShotDraft] = []


def _clamp_span(span: tuple[int, int], line_count: int) -> tuple[int, int]:
    limit = max(line_count, 1)
    start = min(max(span[0], 1), limit)
    end = min(max(span[1], 1), limit)
    if start > end:
        start, end = end, start
    return start, end


@dataclass(frozen=True)
class DraftContext:
    script: str
    characters: dict[str, Character]
    locations: dict[str, Location]
    has_style: bool
    pace: str
    min_shot_s: float
    max_shot_s: float

    @property
    def numbered_script(self) -> str:
        """The script with a 1-based line number before every line, e.g. `"  1| INT. KITCHEN"`."""
        return "\n".join(
            f"{i:3d}| {line}" for i, line in enumerate(self.script.splitlines(), start=1)
        )

    def scene_text(self, scene: SceneDraft) -> str:
        """The raw script lines of `scene.script_span`, clamped to the script length."""
        lines = self.script.splitlines()
        start, end = _clamp_span(scene.script_span, len(lines))
        return "\n".join(lines[start - 1 : end])

    def script_hash(self) -> str:
        return hashlib.sha256(self.script.encode("utf-8")).hexdigest()

    def scene_hash(self, scene: SceneDraft) -> str:
        return hashlib.sha256(self.scene_text(scene).encode("utf-8")).hexdigest()


class DraftProblem(Exception):
    """A draft (or part of one) that cannot be used as-is."""

    def __init__(self, message: str, undefined: list[str] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.undefined = undefined or []


class DrafterError(Exception):
    """The drafter itself failed (LLM call, agent run, ...) — not a bad draft."""

    def __init__(self, message: str, unavailable: bool = False) -> None:
        super().__init__(message)
        self.message = message
        self.unavailable = unavailable


@runtime_checkable
class Drafter(Protocol):
    name: str
    warnings: list[str]  # drafter-side warnings (e.g. agent permission denials), appended to the report

    def outline(self, ctx: DraftContext) -> Outline: ...

    def scene_shots(
        self,
        ctx: DraftContext,
        outline: Outline,
        scene: SceneDraft,
        previous: ShotDraft | None,
        how: str = "call",
        undefined: list[str] | None = None,
    ) -> list[ShotDraft]: ...

    def whole(self, ctx: DraftContext, how: str = "call") -> BreakdownDraft: ...


def _sorted_scene_order(scenes: list[SceneDraft]) -> list[int]:
    """Indices into `scenes`, sorted by `script_span[0]` (stable: ties keep original order)."""
    return sorted(range(len(scenes)), key=lambda i: scenes[i].script_span[0])


def _renumbered_scene_ids(scenes: list[SceneDraft]) -> dict[str, str]:
    """Map each scene's original (model-given) id to its new `sNN` id, in span order.

    Raises `DraftProblem` if two scenes share the same raw id: a dict can only keep one
    mapping per key, so a duplicate would silently steal shots from the scene it collides
    with (that scene would end up with none) instead of failing loudly.
    """
    seen: set[str] = set()
    duplicates: set[str] = set()
    for scene in scenes:
        if scene.id in seen:
            duplicates.add(scene.id)
        seen.add(scene.id)
    if duplicates:
        raise DraftProblem(
            "draft reuses scene id(s): " + ", ".join(sorted(duplicates))
        )

    order = _sorted_scene_order(scenes)
    return {scenes[i].id: f"s{new_no:02d}" for new_no, i in enumerate(order, start=1)}


def _clean_stubs(stubs: list, existing_ids: set[str]) -> list:
    """Normalise stub ids, drop any already in the bible, keep the first of any duplicate."""
    cleaned = []
    seen: set[str] = set()
    for stub in stubs:
        stub_id = normalize_id(stub.id)
        if stub_id in existing_ids or stub_id in seen:
            continue
        seen.add(stub_id)
        cleaned.append(stub.model_copy(update={"id": stub_id}))
    return cleaned


def _coverage_warnings(lines: list[str], scenes: list[SceneDraft]) -> list[str]:
    """One "script lines A–B are not in any scene" per uncovered run of non-blank
    lines. The script's first line is ignored when it starts with `#` (the title)."""
    covered: set[int] = set()
    for scene in scenes:
        start, end = scene.script_span
        covered.update(range(start, end + 1))

    ignored: set[int] = set()
    if lines and lines[0].strip().startswith("#"):
        ignored.add(1)

    warnings: list[str] = []
    run_start: int | None = None
    for i in range(1, len(lines) + 1):
        reportable = i not in covered and i not in ignored and lines[i - 1].strip() != ""
        if reportable:
            if run_start is None:
                run_start = i
        elif run_start is not None:
            warnings.append(f"script lines {run_start}–{i - 1} are not in any scene")
            run_start = None
    if run_start is not None:
        warnings.append(f"script lines {run_start}–{len(lines)} are not in any scene")
    return warnings


def check_outline(outline: Outline, ctx: DraftContext) -> tuple[Outline, list[str]]:
    """Clean and validate an `Outline`. Returns a new `Outline` (the input is never
    mutated) plus warnings about script coverage. Raises `DraftProblem` if the
    outline is unusable (no scenes, or references undefined characters/locations)."""
    if not outline.scenes:
        raise DraftProblem("the outline has no scenes")

    lines = ctx.script.splitlines()
    line_count = len(lines)

    order = _sorted_scene_order(outline.scenes)
    new_scenes: list[SceneDraft] = []
    for new_no, i in enumerate(order, start=1):
        scene = outline.scenes[i]
        span = _clamp_span(scene.script_span, line_count)
        characters = [normalize_id(c) for c in scene.characters if c and c.strip()]
        location = normalize_id(scene.location) if scene.location and scene.location.strip() else None
        new_scenes.append(
            scene.model_copy(
                update={
                    "id": f"s{new_no:02d}",
                    "script_span": span,
                    "characters": characters,
                    "location": location,
                }
            )
        )

    character_stubs = _clean_stubs(outline.characters, set(ctx.characters))
    location_stubs = _clean_stubs(outline.locations, set(ctx.locations))
    style = None if ctx.has_style else outline.style

    allowed_characters = set(ctx.characters) | {c.id for c in character_stubs}
    allowed_locations = set(ctx.locations) | {loc.id for loc in location_stubs}

    undefined: set[str] = set()
    for scene in new_scenes:
        undefined.update(c for c in scene.characters if c not in allowed_characters)
        if scene.location is not None and scene.location not in allowed_locations:
            undefined.add(scene.location)

    if undefined:
        raise DraftProblem(
            "outline references undefined characters or locations",
            undefined=sorted(undefined),
        )

    warnings = _coverage_warnings(lines, new_scenes)
    cleaned = Outline(
        scenes=new_scenes,
        characters=character_stubs,
        locations=location_stubs,
        style=style,
    )
    return cleaned, warnings


def check_shots(
    shots: list[ShotDraft],
    scene: SceneDraft,
    outline: Outline,
    ctx: DraftContext,
) -> list[ShotDraft]:
    """Clean and validate the shots drafted for one (already-cleaned) scene. Returns a
    new list (the input is never mutated). Raises `DraftProblem` if the shot list is
    unusable (empty, a blank action, or a reference to an undefined character/location)."""
    if not shots:
        raise DraftProblem(f"scene {scene.id} has no shots")

    allowed_characters = set(ctx.characters) | {c.id for c in outline.characters}
    allowed_locations = set(ctx.locations) | {loc.id for loc in outline.locations}

    cleaned: list[ShotDraft] = []
    undefined: set[str] = set()
    for index, shot in enumerate(shots):
        if not shot.action.strip():
            raise DraftProblem(f"shot {index} in scene {scene.id} has a blank action")

        duration = max(ctx.min_shot_s, min(shot.duration, ctx.max_shot_s))
        end_frame = shot.end_frame if shot.end_frame == "hold" else None
        start_from: Literal["keyframe", "previous_shot"] = (
            "keyframe" if index == 0 else shot.start_from
        )
        characters = [normalize_id(c) for c in shot.characters if c and c.strip()]
        location = (
            normalize_id(shot.location)
            if shot.location and shot.location.strip()
            else scene.location
        )
        dialogue = shot.dialogue.strip() if shot.dialogue else None
        if dialogue == "":
            dialogue = None

        undefined.update(c for c in characters if c not in allowed_characters)
        if location is not None and location not in allowed_locations:
            undefined.add(location)

        cleaned.append(
            shot.model_copy(
                update={
                    "scene": scene.id,
                    "duration": duration,
                    "end_frame": end_frame,
                    "start_from": start_from,
                    "characters": characters,
                    "location": location,
                    "dialogue": dialogue,
                }
            )
        )

    if undefined:
        raise DraftProblem(
            "shots reference undefined characters or locations",
            undefined=sorted(undefined),
        )

    return cleaned


def split_whole(
    draft: BreakdownDraft, ctx: DraftContext
) -> tuple[Outline, dict[str, list[ShotDraft]], list[str]]:
    """Split a `single`/`agent`-mode whole-film draft into a cleaned outline and its
    shots grouped per (re-numbered) scene. Shots are matched to scenes by the model's
    original scene id, before re-numbering; a shot naming an unknown scene raises
    `DraftProblem`. The returned shots are grouped and re-scened only — not yet run
    through `check_shots`."""
    outline = Outline(
        scenes=draft.scenes,
        characters=draft.characters,
        locations=draft.locations,
        style=draft.style,
    )
    cleaned, warnings = check_outline(outline, ctx)

    old_to_new = _renumbered_scene_ids(draft.scenes)
    shots_by_scene: dict[str, list[ShotDraft]] = {scene.id: [] for scene in cleaned.scenes}
    for shot in draft.shots:
        new_id = old_to_new.get(shot.scene)
        if new_id is None:
            raise DraftProblem(f"shot names unknown scene {shot.scene!r}")
        shots_by_scene[new_id].append(shot.model_copy(update={"scene": new_id}))

    return cleaned, shots_by_scene, warnings
