from __future__ import annotations

import json
from pathlib import Path

import pytest

from filmkit.brain import BrainError
from filmkit.brain.breakdown import (
    AGENT_SYSTEM,
    OUTLINE_SCHEMA,
    OUTLINE_SYSTEM,
    PACE,
    RULES,
    SHOTS_SCHEMA,
    SHOTS_SYSTEM,
    WHOLE_SCHEMA,
    WHOLE_SYSTEM,
    ClaudeDrafter,
)
from filmkit.brain.runner import BrainCall
from filmkit.breakdown import BreakdownDraft, DraftContext, DrafterError, Outline, SceneDraft, ShotDraft
from filmkit.models import BreakdownConfig, Character, Location


# --- stub runner ----------------------------------------------------------------


class StubRunner:
    """Records every `ask` / `ask_agent` call and replays canned replies from a
    queue, in order. A queued `BrainError` is raised instead of returned. An
    `ask_agent` entry may carry a `draft` dict to write to `workdir/draft.json`
    as a side effect, standing in for what a real agent would have written."""

    def __init__(self) -> None:
        self.ask_queue: list[dict | BrainError] = []
        self.agent_queue: list[tuple[dict | BrainError, dict | None]] = []
        self.ask_requests: list[tuple[str, dict, str, BrainCall]] = []
        self.agent_requests: list[tuple[str, str, Path, BrainCall, int, float]] = []

    def queue_ask(self, response: dict | BrainError) -> None:
        self.ask_queue.append(response)

    def queue_agent(self, reply: dict | BrainError, draft: dict | None = None) -> None:
        self.agent_queue.append((reply, draft))

    def ask(self, prompt: str, schema: dict, system: str, call: BrainCall) -> dict:
        self.ask_requests.append((prompt, schema, system, call))
        response = self.ask_queue.pop(0)
        if isinstance(response, BrainError):
            raise response
        return response

    def ask_agent(
        self,
        prompt: str,
        system: str,
        workdir: Path,
        call: BrainCall,
        max_turns: int,
        budget_usd: float,
        tools: tuple[str, ...] = ("Read", "Write", "Edit", "Glob", "Grep"),
    ) -> dict:
        self.agent_requests.append((prompt, system, Path(workdir), call, max_turns, budget_usd))
        reply, draft = self.agent_queue.pop(0)
        if isinstance(reply, BrainError):
            raise reply
        if draft is not None:
            (Path(workdir) / "draft.json").write_text(json.dumps(draft))
        return reply


# --- fixtures --------------------------------------------------------------------

SCRIPT = "\n".join(
    [
        "INT. KITCHEN - DAY",
        "",
        "Mira waves at the camera.",
        "",
        "INT. HALL - DAY",
        "",
        "Theo walks in.",
    ]
)


def make_ctx(**overrides) -> DraftContext:
    defaults = dict(
        script=SCRIPT,
        characters={"mira": Character(name="Mira", description="a girl", tokens="mira tokens")},
        locations={"kitchen": Location(name="Kitchen", tokens="kitchen tokens")},
        has_style=True,
        pace="normal",
        min_shot_s=2,
        max_shot_s=4,
    )
    defaults.update(overrides)
    return DraftContext(**defaults)


def make_outline(**overrides) -> Outline:
    defaults = dict(
        scenes=[
            SceneDraft(id="s01", heading="KITCHEN", summary="Mira waves.", characters=["mira"],
                       location="kitchen", script_span=(1, 3)),
            SceneDraft(id="s02", heading="HALL", summary="Theo walks in.", characters=["theo"],
                       location="hall", script_span=(5, 7)),
        ],
    )
    defaults.update(overrides)
    return Outline(**defaults)


def make_drafter(runner: StubRunner, staging: Path, **config_overrides) -> ClaudeDrafter:
    config = BreakdownConfig(**config_overrides)
    return ClaudeDrafter(runner, config, staging)


# --- exact text: RULES / PACE / the three SYSTEM prompts -------------------------


EXPECTED_RULES = (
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

EXPECTED_PACE = {
    "sparse": "Only the beats the story cannot lose. Prefer one shot per beat, merge what can be merged.",
    "normal": "Conventional coverage: an establishing shot where needed, then the beats, with a reaction where it matters.",
    "dense": "Rich coverage: add cutaways, inserts and reaction shots around the beats.",
}

EXPECTED_OUTLINE_SYSTEM = (
    "You break a film script into scenes for an AI animation pipeline. The script may be a formatted screenplay, "
    "Fountain, prose or notes; use scene headings when present and infer scene breaks when not. Every line of "
    "story belongs to exactly one scene; give 1-based inclusive line numbers from the numbered script. Reuse the "
    "ids of existing characters and locations when the script means the same one. For each character or location "
    "that does not exist yet, write a stub: tokens are a concrete, reusable visual description (who or what it "
    "is, age, hair, clothing, colours — or place, time of day, weather); invent plausible specifics when the "
    "script gives none and say so in the description. Propose a style only if asked. "
    "Reply only through the structured output."
)

EXPECTED_AGENT_SYSTEM = (
    "You are breaking a film script into scenes and shots for an AI animation pipeline. Work only with the "
    "files in the current directory: script.md (the script), bible.json (existing characters, locations, "
    "whether a style exists), RULES.md, SCHEMA.json and, when present, outline.json and TASK.md. Read them "
    "first. Think about structure, then write the result to draft.json in the current directory, valid against "
    "SCHEMA.json. You may rewrite draft.json as often as you like; the last version counts. "
    "Do not write anything else."
)


def test_rules_exact_text():
    assert RULES == EXPECTED_RULES


def test_pace_definitions_exact_text():
    assert PACE == EXPECTED_PACE


def test_outline_system_exact_text():
    assert OUTLINE_SYSTEM == EXPECTED_OUTLINE_SYSTEM


def test_shots_system_exact_text():
    expected = (
        "You turn one scene of a film script into a shot list for an AI animation pipeline.\n"
        + EXPECTED_RULES
        + "\nReply only through the structured output."
    )
    assert SHOTS_SYSTEM == expected


def test_whole_system_exact_text():
    expected = (
        "You break a film script into scenes and turn every scene into a shot list for an AI animation pipeline. "
        "Use scene headings when present and infer scene breaks when not; give 1-based inclusive line numbers from "
        "the numbered script; reuse existing character and location ids and write stubs only for new ones (tokens "
        "are a concrete, reusable visual description).\n"
        + EXPECTED_RULES
        + "\nReply only through the structured output."
    )
    assert WHOLE_SYSTEM == expected


def test_agent_system_exact_text():
    assert AGENT_SYSTEM == EXPECTED_AGENT_SYSTEM


def test_claude_drafter_name_and_prompt_version():
    assert ClaudeDrafter.name == "claude"
    assert ClaudeDrafter.PROMPT_VERSION == "breakdown-1"


# --- schemas ----------------------------------------------------------------------


def test_outline_schema_structure_and_required():
    assert OUTLINE_SCHEMA["type"] == "object"
    assert OUTLINE_SCHEMA["additionalProperties"] is False
    assert set(OUTLINE_SCHEMA["required"]) == {"scenes", "characters", "locations", "style"}

    scene_item = OUTLINE_SCHEMA["properties"]["scenes"]["items"]
    assert scene_item["additionalProperties"] is False
    assert set(scene_item["required"]) == {"id", "heading", "summary", "characters", "location", "script_span"}
    assert scene_item["properties"]["location"]["type"] == ["string", "null"]
    span = scene_item["properties"]["script_span"]
    assert span["minItems"] == 2 and span["maxItems"] == 2

    character_item = OUTLINE_SCHEMA["properties"]["characters"]["items"]
    assert set(character_item["required"]) == {"id", "name", "description", "tokens"}

    location_item = OUTLINE_SCHEMA["properties"]["locations"]["items"]
    assert set(location_item["required"]) == {"id", "name", "tokens"}

    style_schema = OUTLINE_SCHEMA["properties"]["style"]
    assert set(style_schema["type"]) == {"object", "null"}
    assert set(style_schema["required"]) == {"preamble", "reminder"}


def test_shots_schema_structure_and_required():
    assert SHOTS_SCHEMA["type"] == "object"
    assert SHOTS_SCHEMA["additionalProperties"] is False
    assert SHOTS_SCHEMA["required"] == ["shots"]

    shot_item = SHOTS_SCHEMA["properties"]["shots"]["items"]
    assert shot_item["additionalProperties"] is False
    assert set(shot_item["required"]) == {
        "duration", "characters", "location", "action", "camera",
        "dialogue", "start_from", "end_frame", "why",
    }
    assert shot_item["properties"]["start_from"]["enum"] == ["keyframe", "previous_shot"]
    assert shot_item["properties"]["end_frame"]["enum"] == ["hold", None]
    assert shot_item["properties"]["location"]["type"] == ["string", "null"]
    assert shot_item["properties"]["dialogue"]["type"] == ["string", "null"]
    assert "scene" not in shot_item["properties"]


def test_whole_schema_structure_and_required():
    assert WHOLE_SCHEMA["additionalProperties"] is False
    assert set(WHOLE_SCHEMA["required"]) == {"scenes", "characters", "locations", "style", "shots"}

    shot_item = WHOLE_SCHEMA["properties"]["shots"]["items"]
    assert set(shot_item["required"]) == {
        "scene", "duration", "characters", "location", "action", "camera",
        "dialogue", "start_from", "end_frame", "why",
    }
    assert shot_item["properties"]["scene"]["type"] == "string"

    # outline fields are shared with OUTLINE_SCHEMA
    assert WHOLE_SCHEMA["properties"]["scenes"] == OUTLINE_SCHEMA["properties"]["scenes"]
    assert WHOLE_SCHEMA["properties"]["style"] == OUTLINE_SCHEMA["properties"]["style"]


# --- outline() ---------------------------------------------------------------------


def _outline_reply() -> dict:
    return {
        "scenes": [
            {"id": "s01", "heading": "KITCHEN", "summary": "Mira waves.", "characters": ["mira"],
             "location": "kitchen", "script_span": [1, 3]},
        ],
        "characters": [],
        "locations": [],
        "style": None,
    }


def test_outline_uses_outline_schema_and_system_and_call(tmp_path):
    runner = StubRunner()
    runner.queue_ask(_outline_reply())
    drafter = make_drafter(runner, tmp_path / "staging")

    ctx = make_ctx()
    result = drafter.outline(ctx)

    assert len(runner.ask_requests) == 1
    prompt, schema, system, call = runner.ask_requests[0]
    assert schema is OUTLINE_SCHEMA
    assert system is OUTLINE_SYSTEM
    assert call == BrainCall("outline", "-", "-")
    assert isinstance(result, Outline)
    assert result.scenes[0].id == "s01"


def test_outline_prompt_contains_numbered_script_existing_ids_and_style_exists(tmp_path):
    runner = StubRunner()
    runner.queue_ask(_outline_reply())
    drafter = make_drafter(runner, tmp_path / "staging")

    ctx = make_ctx(has_style=True)
    drafter.outline(ctx)

    prompt = runner.ask_requests[0][0]
    assert ctx.numbered_script in prompt
    assert '- mira "Mira": mira tokens' in prompt
    assert '- kitchen "Kitchen": kitchen tokens' in prompt
    assert "STYLE: exists" in prompt


def test_outline_prompt_style_missing_line_when_no_style(tmp_path):
    runner = StubRunner()
    runner.queue_ask(_outline_reply())
    drafter = make_drafter(runner, tmp_path / "staging")

    ctx = make_ctx(has_style=False)
    drafter.outline(ctx)

    prompt = runner.ask_requests[0][0]
    assert "STYLE: missing — propose one only if missing" in prompt


def test_outline_prompt_omits_bible_sections_when_bible_is_empty(tmp_path):
    runner = StubRunner()
    runner.queue_ask(_outline_reply())
    drafter = make_drafter(runner, tmp_path / "staging")

    ctx = make_ctx(characters={}, locations={})
    drafter.outline(ctx)

    prompt = runner.ask_requests[0][0]
    assert "EXISTING CHARACTERS" not in prompt
    assert "EXISTING LOCATIONS" not in prompt


# --- scene_shots(how="call") --------------------------------------------------------


def _shots_reply() -> dict:
    return {
        "shots": [
            {"duration": 3.0, "characters": ["mira"], "location": "kitchen", "action": "Mira waves",
             "camera": "medium shot", "dialogue": None, "start_from": "keyframe", "end_frame": None,
             "why": "opens the scene"},
        ],
    }


def test_scene_shots_call_uses_shots_schema_and_system_and_records_call(tmp_path):
    runner = StubRunner()
    runner.queue_ask(_shots_reply())
    drafter = make_drafter(runner, tmp_path / "staging")

    ctx = make_ctx()
    outline = make_outline()
    scene = outline.scenes[0]

    shots = drafter.scene_shots(ctx, outline, scene, previous=None, how="call")

    assert len(runner.ask_requests) == 1
    prompt, schema, system, call = runner.ask_requests[0]
    assert schema is SHOTS_SCHEMA
    assert system is SHOTS_SYSTEM
    assert call == BrainCall("shots", "s01", "-")
    assert len(shots) == 1
    assert shots[0].scene == "s01"  # injected: the model's reply carries no "scene"
    assert shots[0].action == "Mira waves"


def test_scene_shots_prompt_contains_pace_limits_and_only_its_own_scene_text(tmp_path):
    runner = StubRunner()
    runner.queue_ask(_shots_reply())
    drafter = make_drafter(runner, tmp_path / "staging")

    ctx = make_ctx()
    outline = make_outline()
    scene0, scene1 = outline.scenes

    drafter.scene_shots(ctx, outline, scene0, previous=None, how="call")

    prompt = runner.ask_requests[0][0]
    assert PACE["normal"] in prompt
    assert "2" in prompt and "4" in prompt  # clip limits
    assert ctx.scene_text(scene0) in prompt
    assert ctx.scene_text(scene1) not in prompt


def test_scene_shots_prompt_includes_previous_shot_fields(tmp_path):
    runner = StubRunner()
    runner.queue_ask(_shots_reply())
    drafter = make_drafter(runner, tmp_path / "staging")

    ctx = make_ctx()
    outline = make_outline()
    scene0 = outline.scenes[0]
    previous = ShotDraft(scene="s00", duration=2.0, characters=["mira"], location="kitchen",
                          action="Mira enters", camera="wide shot")

    drafter.scene_shots(ctx, outline, scene0, previous=previous, how="call")

    prompt = runner.ask_requests[0][0]
    assert "PREVIOUS SHOT" in prompt
    assert "Mira enters" in prompt
    assert "wide shot" in prompt


def test_scene_shots_prompt_omits_previous_shot_when_none(tmp_path):
    runner = StubRunner()
    runner.queue_ask(_shots_reply())
    drafter = make_drafter(runner, tmp_path / "staging")

    ctx = make_ctx()
    outline = make_outline()
    drafter.scene_shots(ctx, outline, outline.scenes[0], previous=None, how="call")

    prompt = runner.ask_requests[0][0]
    assert "PREVIOUS SHOT" not in prompt


def test_scene_shots_repair_call_lists_undefined_ids_and_uses_repair_take_id(tmp_path):
    runner = StubRunner()
    runner.queue_ask(_shots_reply())
    drafter = make_drafter(runner, tmp_path / "staging")

    ctx = make_ctx()
    outline = make_outline()
    scene0 = outline.scenes[0]

    drafter.scene_shots(ctx, outline, scene0, previous=None, how="call", undefined=["ghost", "attic"])

    prompt, _, _, call = runner.ask_requests[0]
    assert call == BrainCall("shots", "s01", "repair")
    assert "THESE IDS ARE UNDEFINED" in prompt
    assert "ghost" in prompt
    assert "attic" in prompt


def test_scene_shots_characters_section_lists_used_id_in_full_and_others_by_id(tmp_path):
    runner = StubRunner()
    runner.queue_ask(_shots_reply())
    drafter = make_drafter(runner, tmp_path / "staging")

    ctx = make_ctx(characters={
        "mira": Character(name="Mira", description="", tokens="mira tokens"),
        "theo": Character(name="Theo", description="", tokens="theo tokens"),
    })
    outline = make_outline()
    scene0 = outline.scenes[0]  # uses only "mira"

    drafter.scene_shots(ctx, outline, scene0, previous=None, how="call")

    prompt = runner.ask_requests[0][0]
    assert '- mira "Mira": mira tokens' in prompt
    assert "theo tokens" not in prompt  # theo is unused: only its bare id should appear
    assert "theo" in prompt


# --- whole() -------------------------------------------------------------------------


def _whole_reply() -> dict:
    return {
        "scenes": [
            {"id": "s01", "heading": "KITCHEN", "summary": "Mira waves.", "characters": ["mira"],
             "location": "kitchen", "script_span": [1, 3]},
        ],
        "characters": [],
        "locations": [],
        "style": None,
        "shots": [
            {"scene": "s01", "duration": 3.0, "characters": ["mira"], "location": "kitchen",
             "action": "Mira waves", "camera": "medium shot", "dialogue": None,
             "start_from": "keyframe", "end_frame": None, "why": "opens the scene"},
        ],
    }


def test_whole_call_uses_whole_schema_and_system(tmp_path):
    runner = StubRunner()
    runner.queue_ask(_whole_reply())
    drafter = make_drafter(runner, tmp_path / "staging")

    ctx = make_ctx()
    result = drafter.whole(ctx, how="call")

    assert len(runner.ask_requests) == 1
    prompt, schema, system, call = runner.ask_requests[0]
    assert schema is WHOLE_SCHEMA
    assert system is WHOLE_SYSTEM
    assert call == BrainCall("whole", "-", "-")
    assert isinstance(result, BreakdownDraft)
    assert result.shots[0].scene == "s01"


# --- agent mode: whole ---------------------------------------------------------------


def test_agent_whole_writes_staging_files_and_reads_draft(tmp_path):
    staging = tmp_path / "staging"
    runner = StubRunner()
    runner.queue_agent({"permission_denials": []}, draft=_whole_reply())
    drafter = make_drafter(runner, staging, agent_max_turns=17, agent_budget_usd=1.5)

    ctx = make_ctx()
    result = drafter.whole(ctx, how="agent")

    assert (staging / "script.md").read_text() == ctx.script
    bible = json.loads((staging / "bible.json").read_text())
    assert bible["characters"]["mira"]["tokens"] == "mira tokens"
    assert bible["locations"]["kitchen"]["tokens"] == "kitchen tokens"
    assert bible["style_exists"] is True
    assert RULES in (staging / "RULES.md").read_text()
    schema_written = json.loads((staging / "SCHEMA.json").read_text())
    assert schema_written == WHOLE_SCHEMA
    assert not (staging / "outline.json").exists()
    assert not (staging / "TASK.md").exists()

    assert len(runner.agent_requests) == 1
    prompt, system, workdir, call, max_turns, budget_usd = runner.agent_requests[0]
    assert workdir == staging
    assert system == AGENT_SYSTEM
    assert call == BrainCall("whole", "-", "-")
    assert max_turns == 17
    assert budget_usd == 1.5

    assert isinstance(result, BreakdownDraft)
    assert result.shots[0].scene == "s01"


def test_agent_whole_recreates_staging_each_run_stale_draft_is_gone():
    import shutil
    import tempfile

    staging_dir = tempfile.mkdtemp()
    staging = Path(staging_dir)
    try:
        (staging / "draft.json").write_text(json.dumps({"stale": True}))
        (staging / "leftover.txt").write_text("from a previous run")

        runner = StubRunner()
        # The stub agent does not write a fresh draft.json this time.
        runner.queue_agent({"permission_denials": []}, draft=None)
        drafter = make_drafter(runner, staging)

        ctx = make_ctx()
        with pytest.raises(DrafterError):
            drafter.whole(ctx, how="agent")

        assert not (staging / "leftover.txt").exists()
        assert not (staging / "draft.json").exists()
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def test_agent_whole_records_permission_denials_as_warnings(tmp_path):
    staging = tmp_path / "staging"
    runner = StubRunner()
    denials = [
        {"tool_name": "Write", "tool_input": {"file_path": "/etc/passwd"}},
        {"tool_name": "Read", "tool_input": {"file_path": "/outside/script.md"}},
    ]
    runner.queue_agent({"permission_denials": denials}, draft=_whole_reply())
    drafter = make_drafter(runner, staging)

    drafter.whole(make_ctx(), how="agent")

    assert drafter.warnings == [
        "agent was denied: Write /etc/passwd",
        "agent was denied: Read /outside/script.md",
    ]


def test_agent_whole_missing_draft_json_raises_drafter_error(tmp_path):
    staging = tmp_path / "staging"
    runner = StubRunner()
    runner.queue_agent({"permission_denials": []}, draft=None)
    drafter = make_drafter(runner, staging)

    with pytest.raises(DrafterError):
        drafter.whole(make_ctx(), how="agent")


def test_agent_whole_malformed_draft_json_raises_drafter_error(tmp_path):
    staging = tmp_path / "staging"

    class _BadRunner(StubRunner):
        """Writes unparseable JSON to draft.json instead of a real draft."""

        def ask_agent(self, prompt, system, workdir, call, max_turns, budget_usd, tools=None):
            Path(workdir).mkdir(parents=True, exist_ok=True)
            (Path(workdir) / "draft.json").write_text("not json at all")
            return {"permission_denials": []}

    drafter = make_drafter(_BadRunner(), staging)

    with pytest.raises(DrafterError):
        drafter.whole(make_ctx(), how="agent")


def test_agent_whole_draft_missing_required_shape_raises_drafter_error(tmp_path):
    staging = tmp_path / "staging"
    runner = StubRunner()
    runner.queue_agent({"permission_denials": []}, draft={"nonsense": True})
    drafter = make_drafter(runner, staging)

    with pytest.raises(DrafterError):
        drafter.whole(make_ctx(), how="agent")


def test_agent_whole_usage_limit_brain_error_is_unavailable(tmp_path):
    staging = tmp_path / "staging"
    runner = StubRunner()
    runner.queue_agent(BrainError("usage_limit", "out of quota"))
    drafter = make_drafter(runner, staging)

    with pytest.raises(DrafterError) as exc_info:
        drafter.whole(make_ctx(), how="agent")
    assert exc_info.value.unavailable is True
    assert exc_info.value.message == "out of quota"


# --- agent mode: single scene ---------------------------------------------------------


def _one_scene_shots_reply() -> dict:
    return {
        "shots": [
            {"duration": 3.0, "characters": ["theo"], "location": "hall", "action": "Theo walks in",
             "camera": "wide shot", "dialogue": None, "start_from": "keyframe", "end_frame": None,
             "why": "opens the scene"},
        ],
    }


def test_agent_scene_writes_seven_staging_files_and_reads_draft(tmp_path):
    staging = tmp_path / "staging"
    runner = StubRunner()
    runner.queue_agent({"permission_denials": []}, draft=_one_scene_shots_reply())
    drafter = make_drafter(runner, staging, agent_max_turns=9, agent_budget_usd=0.75)

    ctx = make_ctx()
    outline = make_outline()
    scene1 = outline.scenes[1]
    previous = ShotDraft(scene="s01", duration=3.0, characters=["mira"], location="kitchen",
                          action="Mira waves", camera="medium shot")

    shots = drafter.scene_shots(ctx, outline, scene1, previous=previous, how="agent",
                                 undefined=["attic"])

    for name in ("script.md", "bible.json", "RULES.md", "SCHEMA.json", "outline.json", "TASK.md"):
        assert (staging / name).exists(), name
    assert (staging / "draft.json").exists()

    schema_written = json.loads((staging / "SCHEMA.json").read_text())
    assert schema_written == SHOTS_SCHEMA

    task_text = (staging / "TASK.md").read_text()
    assert scene1.id in task_text
    assert ctx.scene_text(scene1) in task_text
    assert "Mira waves" in task_text  # previous shot
    assert "attic" in task_text  # undefined ids

    outline_written = json.loads((staging / "outline.json").read_text())
    assert outline_written["scenes"][0]["id"] == "s01"

    prompt, system, workdir, call, max_turns, budget_usd = runner.agent_requests[0]
    assert workdir == staging
    assert call == BrainCall("shots", "s02", "repair")
    assert max_turns == 9
    assert budget_usd == 0.75

    assert len(shots) == 1
    assert shots[0].scene == "s02"  # injected from the scene, not the model
    assert shots[0].action == "Theo walks in"


def test_agent_scene_without_undefined_uses_non_repair_call(tmp_path):
    staging = tmp_path / "staging"
    runner = StubRunner()
    runner.queue_agent({"permission_denials": []}, draft=_one_scene_shots_reply())
    drafter = make_drafter(runner, staging)

    ctx = make_ctx()
    outline = make_outline()
    scene1 = outline.scenes[1]

    drafter.scene_shots(ctx, outline, scene1, previous=None, how="agent")

    call = runner.agent_requests[0][3]
    assert call == BrainCall("shots", "s02", "-")


# --- fix round 1: staging I/O failures never escape as a raw OSError ----------------


def test_agent_staging_failure_becomes_drafter_error_and_never_calls_agent(tmp_path):
    """`staging`'s parent is a regular file, so `mkdir(parents=True)` inside
    `_stage` must raise an `OSError` -- it must surface as `DrafterError`,
    not a raw traceback, and `ask_agent` must never be reached."""
    blocker = tmp_path / "blocker"
    blocker.write_text("not a directory")
    staging = blocker / "staging"

    runner = StubRunner()
    runner.queue_agent({"permission_denials": []}, draft=_whole_reply())
    drafter = make_drafter(runner, staging)

    with pytest.raises(DrafterError) as exc_info:
        drafter.whole(make_ctx(), how="agent")

    assert "agent staging failed" in exc_info.value.message
    assert runner.agent_requests == []


def test_agent_staging_failure_via_schema_write_never_calls_agent(tmp_path, monkeypatch):
    """A failure writing one of the *extra* per-mode staging files (here
    SCHEMA.json, written after `_stage` succeeds) must also become a
    `DrafterError` before `ask_agent` is ever called."""
    staging = tmp_path / "staging"
    real_write_text = Path.write_text

    def failing_write_text(self, *args, **kwargs):
        if self.name == "SCHEMA.json":
            raise OSError("disk full")
        return real_write_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", failing_write_text)

    runner = StubRunner()
    runner.queue_agent({"permission_denials": []}, draft=_whole_reply())
    drafter = make_drafter(runner, staging)

    with pytest.raises(DrafterError) as exc_info:
        drafter.whole(make_ctx(), how="agent")

    assert "agent staging failed" in exc_info.value.message
    assert runner.agent_requests == []


def test_agent_read_draft_os_error_becomes_drafter_error(tmp_path, monkeypatch):
    """A failure reading `draft.json` back (permission error, I/O error, ...)
    must also become a `DrafterError`, not a raw `OSError`."""
    staging = tmp_path / "staging"
    runner = StubRunner()
    runner.queue_agent({"permission_denials": []}, draft=_whole_reply())
    drafter = make_drafter(runner, staging)

    real_read_text = Path.read_text

    def failing_read_text(self, *args, **kwargs):
        if self.name == "draft.json":
            raise OSError("permission denied")
        return real_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", failing_read_text)

    with pytest.raises(DrafterError) as exc_info:
        drafter.whole(make_ctx(), how="agent")

    assert "agent staging failed" in exc_info.value.message


# --- fix round 1: an unknown pace is a DrafterError, not a raw KeyError ------------


def test_scene_shots_unknown_pace_raises_drafter_error_not_key_error(tmp_path):
    runner = StubRunner()
    drafter = make_drafter(runner, tmp_path / "staging")

    ctx = make_ctx(pace="ludicrous")
    outline = make_outline()

    with pytest.raises(DrafterError) as exc_info:
        drafter.scene_shots(ctx, outline, outline.scenes[0], previous=None, how="call")

    assert "unknown pace" in exc_info.value.message
    assert "ludicrous" in exc_info.value.message
    assert runner.ask_requests == []  # fails before ever calling the runner


def test_whole_call_unknown_pace_raises_drafter_error(tmp_path):
    runner = StubRunner()
    drafter = make_drafter(runner, tmp_path / "staging")

    ctx = make_ctx(pace="ludicrous")

    with pytest.raises(DrafterError) as exc_info:
        drafter.whole(ctx, how="call")

    assert "unknown pace" in exc_info.value.message
    assert runner.ask_requests == []


# --- fix round 1: direct call-mode failure paths -----------------------------------


def test_outline_usage_limit_brain_error_is_unavailable(tmp_path):
    runner = StubRunner()
    runner.queue_ask(BrainError("usage_limit", "out of quota"))
    drafter = make_drafter(runner, tmp_path / "staging")

    with pytest.raises(DrafterError) as exc_info:
        drafter.outline(make_ctx())

    assert exc_info.value.unavailable is True
    assert exc_info.value.message == "out of quota"


def test_scene_shots_call_malformed_reply_missing_action_raises_drafter_error(tmp_path):
    runner = StubRunner()
    runner.queue_ask({
        "shots": [
            {"duration": 3.0, "characters": ["mira"], "location": "kitchen",
             "camera": "medium shot", "dialogue": None, "start_from": "keyframe",
             "end_frame": None, "why": "opens the scene"},  # no "action"
        ],
    })
    drafter = make_drafter(runner, tmp_path / "staging")

    ctx = make_ctx()
    outline = make_outline()

    with pytest.raises(DrafterError):
        drafter.scene_shots(ctx, outline, outline.scenes[0], previous=None, how="call")
