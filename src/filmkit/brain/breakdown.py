"""ClaudeDrafter: turns a script into scenes and shots by calling the headless
`claude` CLI (through `ClaudeRunner`) in three modes -- `scenes` (one outline
call, then one call per scene), `single` (one call for the whole film) and
`agent` (a confined coding agent that writes `draft.json` in a staging
folder).

Its output has no authority: `filmkit.breakdown.draft`'s `check_outline` /
`check_shots` / `split_whole` police everything this module produces before
`assemble` ever writes a file. This module only builds prompts and schemas,
sends them through a `ClaudeRunner`, and turns the raw reply into the shared
draft types.
"""

from __future__ import annotations

import json
import shutil
from contextlib import contextmanager
from pathlib import Path

from pydantic import ValidationError

from ..breakdown.draft import (
    BreakdownDraft,
    DraftContext,
    DrafterError,
    Outline,
    SceneDraft,
    ShotDraft,
)
from ..models import BreakdownConfig, Character, Location
from . import BrainError
from .runner import BrainCall, ClaudeRunner

# --- shared pipeline knowledge -------------------------------------------------

RULES = (
    "Rules of this pipeline — every shot must obey them:\n"
    "- One simple action per shot. If a beat has two actions, make two shots.\n"
    "- Each clip lasts 2 to 4 seconds. Longer clips drift and must not be planned.\n"
    "- State what must NOT change during the shot (\"the door stays open\", \"she is the only person in the scene\").\n"
    "- A pose or expression that must be held: 2 seconds and end_frame \"hold\". Describe stillness, not a sequence.\n"
    "- start_from \"previous_shot\" only when the shot continues the previous shot's motion in the same framing.\n"
    "- Every shot has a location.\n"
    "- Name only the characters who are visible. Say \"the only person in the scene\" when that is true.\n"
    "- Never put readable text, signs, captions or titles in a shot.\n"
    "- Never describe opening or closing something that could reveal content the script does not define.\n"
    "- Do not describe character appearance, art style or location details in \"action\": they are added automatically\n"
    "  from the bible. \"action\" says who does what; \"camera\" says framing and camera movement.\n"
    "- Dialogue: the speaker is on screen in a medium or close shot; duration is about (words / 2.5) seconds within the\n"
    "  clip limits; a line too long for one clip is split across shots or covered by a listener's reaction shot.\n"
    "  Put the line in \"dialogue\" as \"SPEAKER: line\". \"action\" describes talking and never quotes the line.\n"
    "- \"why\" is one short sentence: what this shot is for."
)

PACE: dict[str, str] = {
    "sparse": "Only the beats the story cannot lose. Prefer one shot per beat, merge what can be merged.",
    "normal": "Conventional coverage: an establishing shot where needed, then the beats, with a reaction where it matters.",
    "dense": "Rich coverage: add cutaways, inserts and reaction shots around the beats.",
}

OUTLINE_SYSTEM = (
    "You break a film script into scenes for an AI animation pipeline. The script may be a formatted screenplay, "
    "Fountain, prose or notes; use scene headings when present and infer scene breaks when not. Every line of "
    "story belongs to exactly one scene; give 1-based inclusive line numbers from the numbered script. Reuse the "
    "ids of existing characters and locations when the script means the same one. For each character or location "
    "that does not exist yet, write a stub: tokens are a concrete, reusable visual description (who or what it "
    "is, age, hair, clothing, colours — or place, time of day, weather); invent plausible specifics when the "
    "script gives none and say so in the description. Propose a style only if asked. "
    "Reply only through the structured output."
)

SHOTS_SYSTEM = (
    "You turn one scene of a film script into a shot list for an AI animation pipeline.\n"
    + RULES
    + "\nReply only through the structured output."
)

WHOLE_SYSTEM = (
    "You break a film script into scenes and turn every scene into a shot list for an AI animation pipeline. "
    "Use scene headings when present and infer scene breaks when not; give 1-based inclusive line numbers from "
    "the numbered script; reuse existing character and location ids and write stubs only for new ones (tokens "
    "are a concrete, reusable visual description).\n"
    + RULES
    + "\nReply only through the structured output."
)

AGENT_SYSTEM = (
    "You are breaking a film script into scenes and shots for an AI animation pipeline. Work only with the "
    "files in the current directory: script.md (the script), bible.json (existing characters, locations, "
    "whether a style exists), RULES.md, SCHEMA.json and, when present, outline.json and TASK.md. Read them "
    "first. Think about structure, then write the result to draft.json in the current directory, valid against "
    "SCHEMA.json. You may rewrite draft.json as often as you like; the last version counts. "
    "Do not write anything else."
)

_AGENT_WHOLE_PROMPT = (
    "Break the script in this directory into scenes and shots. "
    "Follow RULES.md and write draft.json matching SCHEMA.json."
)

_AGENT_SCENE_PROMPT = (
    "Draft the shots for the scene described in TASK.md. "
    "Follow RULES.md and write draft.json matching SCHEMA.json."
)

# --- schemas --------------------------------------------------------------------

_SCENE_ITEM_SCHEMA: dict = {
    "type": "object",
    "additionalProperties": False,
    "required": ["id", "heading", "summary", "characters", "location", "script_span"],
    "properties": {
        "id": {"type": "string"},
        "heading": {"type": "string"},
        "summary": {"type": "string"},
        "characters": {"type": "array", "items": {"type": "string"}},
        "location": {"type": ["string", "null"]},
        "script_span": {"type": "array", "items": {"type": "integer"}, "minItems": 2, "maxItems": 2},
    },
}

_CHARACTER_STUB_SCHEMA: dict = {
    "type": "object",
    "additionalProperties": False,
    "required": ["id", "name", "description", "tokens"],
    "properties": {
        "id": {"type": "string"},
        "name": {"type": "string"},
        "description": {"type": "string"},
        "tokens": {"type": "string"},
    },
}

_LOCATION_STUB_SCHEMA: dict = {
    "type": "object",
    "additionalProperties": False,
    "required": ["id", "name", "tokens"],
    "properties": {
        "id": {"type": "string"},
        "name": {"type": "string"},
        "tokens": {"type": "string"},
    },
}

_STYLE_ITEM_SCHEMA: dict = {
    "type": ["object", "null"],
    "additionalProperties": False,
    "required": ["preamble", "reminder"],
    "properties": {
        "preamble": {"type": "string"},
        "reminder": {"type": "string"},
    },
}

_OUTLINE_PROPERTIES: dict = {
    "scenes": {"type": "array", "items": _SCENE_ITEM_SCHEMA},
    "characters": {"type": "array", "items": _CHARACTER_STUB_SCHEMA},
    "locations": {"type": "array", "items": _LOCATION_STUB_SCHEMA},
    "style": _STYLE_ITEM_SCHEMA,
}

OUTLINE_SCHEMA: dict = {
    "type": "object",
    "additionalProperties": False,
    "required": ["scenes", "characters", "locations", "style"],
    "properties": dict(_OUTLINE_PROPERTIES),
}

_SHOT_PROPERTIES: dict = {
    "duration": {"type": "number"},
    "characters": {"type": "array", "items": {"type": "string"}},
    "location": {"type": ["string", "null"]},
    "action": {"type": "string"},
    "camera": {"type": "string"},
    "dialogue": {"type": ["string", "null"]},
    "start_from": {"type": "string", "enum": ["keyframe", "previous_shot"]},
    "end_frame": {"enum": ["hold", None]},
    "why": {"type": "string"},
}

_SHOT_ITEM_SCHEMA: dict = {
    "type": "object",
    "additionalProperties": False,
    "required": list(_SHOT_PROPERTIES),
    "properties": dict(_SHOT_PROPERTIES),
}

SHOTS_SCHEMA: dict = {
    "type": "object",
    "additionalProperties": False,
    "required": ["shots"],
    "properties": {
        "shots": {"type": "array", "items": _SHOT_ITEM_SCHEMA},
    },
}

_WHOLE_SHOT_ITEM_SCHEMA: dict = {
    "type": "object",
    "additionalProperties": False,
    "required": ["scene", *_SHOT_PROPERTIES],
    "properties": {"scene": {"type": "string"}, **_SHOT_PROPERTIES},
}

WHOLE_SCHEMA: dict = {
    "type": "object",
    "additionalProperties": False,
    "required": ["scenes", "characters", "locations", "style", "shots"],
    "properties": {
        **_OUTLINE_PROPERTIES,
        "shots": {"type": "array", "items": _WHOLE_SHOT_ITEM_SCHEMA},
    },
}

# --- prompt section builders ----------------------------------------------------


def _bible_line(item_id: str, name: str, tokens: str) -> str:
    return f'- {item_id} "{name}": {tokens}'


def _characters_section(characters: dict[str, Character]) -> str:
    lines = ["EXISTING CHARACTERS"]
    lines.extend(_bible_line(cid, c.name, c.tokens) for cid, c in characters.items())
    return "\n".join(lines)


def _locations_section(locations: dict[str, Location]) -> str:
    lines = ["EXISTING LOCATIONS"]
    lines.extend(_bible_line(lid, loc.name, loc.tokens) for lid, loc in locations.items())
    return "\n".join(lines)


def _style_line(has_style: bool) -> str:
    return "STYLE: exists" if has_style else "STYLE: missing — propose one only if missing"


def _script_section(ctx: DraftContext) -> str:
    return f"SCRIPT (numbered)\n{ctx.numbered_script}"


def _outline_prompt(ctx: DraftContext) -> str:
    sections = []
    if ctx.characters:
        sections.append(_characters_section(ctx.characters))
    if ctx.locations:
        sections.append(_locations_section(ctx.locations))
    sections.append(_style_line(ctx.has_style))
    sections.append(_script_section(ctx))
    return "\n\n".join(sections)


def _pace_line(pace: str) -> str:
    if pace not in PACE:
        raise DrafterError(f"unknown pace '{pace}'")
    return f"PACE: {pace} — {PACE[pace]}"


def _clip_limits_line(ctx: DraftContext) -> str:
    return f"CLIP LIMITS: {ctx.min_shot_s}–{ctx.max_shot_s} seconds"


def _merged_characters(ctx: DraftContext, outline: Outline) -> dict[str, tuple[str, str]]:
    merged = {cid: (c.name, c.tokens) for cid, c in ctx.characters.items()}
    merged.update({stub.id: (stub.name, stub.tokens) for stub in outline.characters})
    return merged


def _merged_locations(ctx: DraftContext, outline: Outline) -> dict[str, tuple[str, str]]:
    merged = {lid: (loc.name, loc.tokens) for lid, loc in ctx.locations.items()}
    merged.update({stub.id: (stub.name, stub.tokens) for stub in outline.locations})
    return merged


def _bible_section(title: str, items: dict[str, tuple[str, str]], used_ids: list[str]) -> str | None:
    """`title` section: a full detail line for every id in `used_ids`, plus every
    other known id as one trailing one-line list -- omitted entirely when `items`
    is empty."""
    if not items:
        return None
    used = set(used_ids)
    lines = [title]
    others: list[str] = []
    for item_id, (name, tokens) in items.items():
        if item_id in used:
            lines.append(_bible_line(item_id, name, tokens))
        else:
            others.append(item_id)
    if others:
        lines.append("other ids: " + ", ".join(others))
    return "\n".join(lines)


def _scene_heading_section(scene: SceneDraft) -> str:
    lines = [f"SCENE {scene.id}: {scene.heading}"]
    if scene.summary:
        lines.append(scene.summary)
    return "\n".join(lines)


def _scene_text_section(ctx: DraftContext, scene: SceneDraft) -> str:
    return f"SCENE TEXT\n{ctx.scene_text(scene)}"


def _previous_shot_section(previous: ShotDraft | None) -> str | None:
    if previous is None:
        return None
    lines = [
        "PREVIOUS SHOT",
        f"action: {previous.action}",
        f"camera: {previous.camera}",
        f"characters: {', '.join(previous.characters)}",
        f"location: {previous.location or ''}",
    ]
    return "\n".join(lines)


def _undefined_section(undefined: list[str] | None) -> str | None:
    if not undefined:
        return None
    return "THESE IDS ARE UNDEFINED — use only the ids listed above: " + ", ".join(undefined)


def _scene_prompt(
    ctx: DraftContext,
    outline: Outline,
    scene: SceneDraft,
    previous: ShotDraft | None,
    undefined: list[str] | None,
) -> str:
    sections = [_pace_line(ctx.pace), _clip_limits_line(ctx)]

    chars_section = _bible_section("CHARACTERS", _merged_characters(ctx, outline), scene.characters)
    if chars_section:
        sections.append(chars_section)

    used_locations = [scene.location] if scene.location else []
    locs_section = _bible_section("LOCATIONS", _merged_locations(ctx, outline), used_locations)
    if locs_section:
        sections.append(locs_section)

    sections.append(_scene_heading_section(scene))
    sections.append(_scene_text_section(ctx, scene))

    previous_section = _previous_shot_section(previous)
    if previous_section:
        sections.append(previous_section)

    undefined_section = _undefined_section(undefined)
    if undefined_section:
        sections.append(undefined_section)

    return "\n\n".join(sections)


def _whole_prompt(ctx: DraftContext) -> str:
    sections = [
        _outline_prompt(ctx),
        _pace_line(ctx.pace),
        _clip_limits_line(ctx),
        RULES,
        "Draft the scenes and their shots together for the whole script.",
    ]
    return "\n\n".join(sections)


def _rules_md(ctx: DraftContext) -> str:
    return "\n\n".join([RULES, _pace_line(ctx.pace), _clip_limits_line(ctx)])


def _bible_json(ctx: DraftContext) -> dict:
    return {
        "characters": {
            cid: {"name": c.name, "description": c.description, "tokens": c.tokens}
            for cid, c in ctx.characters.items()
        },
        "locations": {lid: {"name": loc.name, "tokens": loc.tokens} for lid, loc in ctx.locations.items()},
        "style_exists": ctx.has_style,
    }


def _task_md(ctx: DraftContext, scene: SceneDraft, previous: ShotDraft | None, undefined: list[str] | None) -> str:
    lines = [f"Draft only scene {scene.id}: {scene.heading}."]
    if scene.summary:
        lines.append(scene.summary)
    lines.append("")
    lines.append(_scene_text_section(ctx, scene))

    previous_section = _previous_shot_section(previous)
    if previous_section:
        lines.append("")
        lines.append(previous_section)

    undefined_section = _undefined_section(undefined)
    if undefined_section:
        lines.append("")
        lines.append(undefined_section)

    return "\n".join(lines)


@contextmanager
def _staging_errors():
    """Turn any `OSError` from agent-mode staging I/O (`rmtree`/`mkdir`/
    `write_text`/`read_text`) into a `DrafterError`.

    `filmkit.breakdown.run` only catches `DrafterError` and `DraftProblem`
    around a drafter call; without this, a permission error, a full disk, or
    `mkdir` failing after a silently-ignored `rmtree` would escape a whole
    breakdown run as a raw traceback instead of failing just this scene/run.
    """
    try:
        yield
    except OSError as e:
        raise DrafterError(f"agent staging failed: {e}") from e


# --- ClaudeDrafter ----------------------------------------------------------------


class ClaudeDrafter:
    """A `Drafter` backed by a `ClaudeRunner` (a headless `claude` CLI call)."""

    name = "claude"
    PROMPT_VERSION = "breakdown-1"

    def __init__(self, runner: ClaudeRunner, config: BreakdownConfig, staging: Path) -> None:
        self.runner = runner
        self.config = config
        self.staging = Path(staging)
        self.warnings: list[str] = []

    # --- Drafter protocol -------------------------------------------------

    def outline(self, ctx: DraftContext) -> Outline:
        prompt = _outline_prompt(ctx)
        call = BrainCall("outline", "-", "-")
        raw = self._ask(prompt, OUTLINE_SCHEMA, OUTLINE_SYSTEM, call)
        return self._validate(Outline, raw)

    def scene_shots(
        self,
        ctx: DraftContext,
        outline: Outline,
        scene: SceneDraft,
        previous: ShotDraft | None,
        how: str = "call",
        undefined: list[str] | None = None,
    ) -> list[ShotDraft]:
        call = BrainCall("shots", scene.id, "repair" if undefined else "-")
        if how == "agent":
            raw = self._run_agent_scene(ctx, outline, scene, previous, undefined, call)
        else:
            prompt = _scene_prompt(ctx, outline, scene, previous, undefined)
            raw = self._ask(prompt, SHOTS_SCHEMA, SHOTS_SYSTEM, call)
        # SHOTS_SCHEMA shots carry no "scene" (redundant -- the call is already
        # scoped to one scene); ShotDraft requires it, so it is filled in here.
        raw_shots = [{**item, "scene": scene.id} for item in raw.get("shots", [])]
        return self._validate_list(ShotDraft, raw_shots)

    def whole(self, ctx: DraftContext, how: str = "call") -> BreakdownDraft:
        call = BrainCall("whole", "-", "-")
        if how == "agent":
            raw = self._run_agent_whole(ctx, call)
        else:
            prompt = _whole_prompt(ctx)
            raw = self._ask(prompt, WHOLE_SCHEMA, WHOLE_SYSTEM, call)
        return self._validate(BreakdownDraft, raw)

    # --- call-mode plumbing -------------------------------------------------

    def _ask(self, prompt: str, schema: dict, system: str, call: BrainCall) -> dict:
        try:
            return self.runner.ask(prompt, schema, system, call)
        except BrainError as err:
            raise DrafterError(err.message, unavailable=err.unavailable) from err

    def _validate(self, model_cls, raw: dict):
        try:
            return model_cls.model_validate(raw)
        except ValidationError as e:
            raise DrafterError(str(e)) from e

    def _validate_list(self, model_cls, raw_items: list) -> list:
        try:
            return [model_cls.model_validate(item) for item in raw_items]
        except ValidationError as e:
            raise DrafterError(str(e)) from e

    # --- agent-mode plumbing -------------------------------------------------

    def _stage(self, ctx: DraftContext) -> None:
        with _staging_errors():
            shutil.rmtree(self.staging, ignore_errors=True)
            self.staging.mkdir(parents=True)
            (self.staging / "script.md").write_text(ctx.script)
            (self.staging / "bible.json").write_text(json.dumps(_bible_json(ctx), indent=2))
            (self.staging / "RULES.md").write_text(_rules_md(ctx))

    def _call_agent(self, prompt: str, call: BrainCall) -> None:
        try:
            reply = self.runner.ask_agent(
                prompt, AGENT_SYSTEM, self.staging, call,
                self.config.agent_max_turns, self.config.agent_budget_usd,
            )
        except BrainError as err:
            raise DrafterError(err.message, unavailable=err.unavailable) from err

        for denial in reply.get("permission_denials") or []:
            tool = denial.get("tool_name", "?")
            file_path = (denial.get("tool_input") or {}).get("file_path", "?")
            self.warnings.append(f"agent was denied: {tool} {file_path}")

    def _read_draft(self) -> dict:
        path = self.staging / "draft.json"
        with _staging_errors():
            if not path.exists():
                raise DrafterError("agent did not write draft.json")
            text = path.read_text()
        try:
            data = json.loads(text)
        except json.JSONDecodeError as e:
            raise DrafterError(f"draft.json is not valid JSON: {e}") from e
        if not isinstance(data, dict):
            raise DrafterError("draft.json must contain a JSON object")
        return data

    def _run_agent_whole(self, ctx: DraftContext, call: BrainCall) -> dict:
        self._stage(ctx)
        with _staging_errors():
            (self.staging / "SCHEMA.json").write_text(json.dumps(WHOLE_SCHEMA, indent=2))
        self._call_agent(_AGENT_WHOLE_PROMPT, call)
        return self._read_draft()

    def _run_agent_scene(
        self,
        ctx: DraftContext,
        outline: Outline,
        scene: SceneDraft,
        previous: ShotDraft | None,
        undefined: list[str] | None,
        call: BrainCall,
    ) -> dict:
        self._stage(ctx)
        with _staging_errors():
            (self.staging / "SCHEMA.json").write_text(json.dumps(SHOTS_SCHEMA, indent=2))
            (self.staging / "outline.json").write_text(outline.model_dump_json(indent=2))
            (self.staging / "TASK.md").write_text(_task_md(ctx, scene, previous, undefined))
        self._call_agent(_AGENT_SCENE_PROMPT, call)
        return self._read_draft()
