"""SoundPlanner: one headless `claude` call that drafts sound.yaml — ambience over runs of beats and a few spot
effects — from the storyboard. FakeSoundPlanner is the deterministic, no-LLM stand-in."""

from __future__ import annotations

from typing import Protocol

from pydantic import ValidationError

from filmkit.brain import BrainError
from filmkit.brain.runner import BrainCall, ClaudeRunner

from ..models import Story
from ..project import StoryProject
from ..sound.plan import (AmbienceCue, EffectCue, SoundPlan, load_plan, merge_new_cues, plan_path, save_plan,
                          tidy_draft, unplanned)

NARRATION_WORDS = 40

SOUND_PLAN_SCHEMA: dict = {
    "type": "object",
    "additionalProperties": False,
    "required": ["ambience", "effects"],
    "properties": {
        "ambience": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["id", "first", "last", "prompt"],
            "properties": {"id": {"type": "string"}, "first": {"type": "string"}, "last": {"type": "string"},
                           "prompt": {"type": "string"}}}},
        "effects": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["id", "beat", "at", "seconds", "prompt"],
            "properties": {"id": {"type": "string"}, "beat": {"type": "string"}, "at": {"type": "number"},
                           "seconds": {"type": "number"}, "prompt": {"type": "string"}}}},
    },
}

SOUND_PLAN_SYSTEM = (
    "You design the sound for a narrated illustrated story: a quiet ambience bed under stretches of the story and a "
    "few spot effects. You receive the story's beats in order (id | kind | picture | places | narration).\n"
    "Ambience: give each stretch where the story is somewhere a cue with ids a01, a02, … covering a run of beats "
    "from `first` to `last` (inclusive, in story order, never overlapping). Leave out stretches with no real place, "
    "such as abstract diagrams or explainer graphics; cards may sit inside a range. Describe the sound literally and "
    "concretely, as a sound designer would brief a sound library (\"wind over fine dust, faint low rumble\"), with "
    "no music, no singing and no speech or words.\n"
    "Effects: use them sparingly, only for a clearly audible event the picture shows (a launch, a door, applause), "
    "with ids e01, e02, …; `beat` is an image beat, `at` the seconds into that beat, `seconds` 1 to 10. Describe a "
    "single sound event literally, with no music or speech.\n"
    "Everything sits quietly under narration and music. Reply only through the structured output."
)


class SoundPlanner(Protocol):
    name: str

    def plan(self, story: Story, briefs: list[str],
             existing: list[str] | None = None) -> tuple[SoundPlan, list[str]]: ...


def beat_briefs(project: StoryProject) -> list[str]:
    board = project.storyboard()
    cast = project.cast()
    out: list[str] = []
    for beat in board.beats if board else []:
        if beat.kind == "card" and beat.card is not None:
            out.append(f"{beat.id} | card | {beat.card.type}: {beat.card.title or beat.card.heading}")
            continue
        places = [f"{cast[c].name} — {cast[c].description}" for c in beat.cast
                  if c in cast and cast[c].kind == "place"]
        words = " ".join(" ".join(ln.text for ln in beat.lines).split()[:NARRATION_WORDS])
        out.append(f"{beat.id} | image | {beat.picture} | places: {'; '.join(places) or '-'} | narration: {words or '-'}")
    return out


def _prompt(story: Story, briefs: list[str], existing: list[str] | None = None) -> str:
    lines = [f"Story title: {story.title}", f"Style: {story.style or '(none given)'}", "Beats:", *briefs]
    if existing:
        lines += ["", "Already planned (keep these; add cues only for the beats above, never overlapping these):",
                  *existing]
    return "\n".join(lines)


class ClaudeSoundPlanner:
    name = "claude"

    def __init__(self, runner: ClaudeRunner) -> None:
        self.runner = runner

    def plan(self, story: Story, briefs: list[str],
             existing: list[str] | None = None) -> tuple[SoundPlan, list[str]]:
        reply = self.runner.ask(_prompt(story, briefs, existing), SOUND_PLAN_SCHEMA, SOUND_PLAN_SYSTEM,
                                BrainCall("sound_plan", "-", "-"))
        if not isinstance(reply, dict) or not isinstance(reply.get("ambience"), list) \
                or not isinstance(reply.get("effects"), list):
            raise BrainError("invalid_reply", "the sound plan reply has no ambience and effects lists")
        notes: list[str] = []
        ambience: list[AmbienceCue] = []
        effects: list[EffectCue] = []
        for key, model, bucket in (("ambience", AmbienceCue, ambience), ("effects", EffectCue, effects)):
            for raw in reply[key]:
                try:
                    bucket.append(model.model_validate(raw))
                except ValidationError as e:
                    label = raw.get("id", "?") if isinstance(raw, dict) else "?"
                    notes.append(f"dropped {label}: {e.errors()[0]['msg']}")
        return SoundPlan(ambience=ambience, effects=effects), notes


class FakeSoundPlanner:
    name = "fake"

    def plan(self, story: Story, briefs: list[str],
             existing: list[str] | None = None) -> tuple[SoundPlan, list[str]]:
        images = [b.split(" | ", 1)[0] for b in briefs if " | image | " in b]
        if not images:
            return SoundPlan(), []
        return SoundPlan(
            ambience=[AmbienceCue(id="a01", first=images[0], last=images[-1], prompt="soft room tone, distant wind")],
            effects=[EffectCue(id="e01", beat=images[0], at=0.0, seconds=2, prompt="a single soft wooden knock")],
        ), []


def draft_plan(project: StoryProject, planner: SoundPlanner) -> tuple[SoundPlan, list[str]]:
    plan, notes = planner.plan(project.story, beat_briefs(project))
    tidy, more = tidy_draft(plan, project.storyboard())
    board = project.storyboard()
    return tidy.model_copy(update={"planned": [b.id for b in board.beats] if board else []}), notes + more


def _describe(cue) -> str:
    if isinstance(cue, AmbienceCue):
        return f"{cue.id} {cue.first}–{cue.last}: {cue.prompt}"
    return f"{cue.id} {cue.beat} at {cue.at:g}s: {cue.prompt}"


def plan_new_beats(project: StoryProject, planner: SoundPlanner) -> tuple[SoundPlan, list[str]] | None:
    """Cues for the beats a re-storyboard added, merged into the existing plan and saved — refused when sound.yaml
    changed meanwhile (a cue edited during the brain call). None when there is no plan or every beat has been
    considered."""
    path = plan_path(project)
    before = path.read_bytes() if path.is_file() else b""
    plan, board = load_plan(project), project.storyboard()
    if plan is None or board is None:
        return None
    new_ids = set(unplanned(plan, board))
    if not new_ids:
        return None
    briefs = [b for b in beat_briefs(project) if b.split(" | ", 1)[0] in new_ids]
    drafted, notes = planner.plan(project.story, briefs, [_describe(c) for c in plan.cues()])
    merged, more = merge_new_cues(plan, drafted, board)
    save_plan(project, merged, expect=before)
    return merged, notes + more
