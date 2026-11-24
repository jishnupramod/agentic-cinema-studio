from __future__ import annotations

from filmkit.brain import BrainError
import pytest

from storykit.brain import sound_plan as bsp
from storykit.project import StoryProject
from storykit.sound.plan import SoundPlan


class Stub:
    def __init__(self, reply):
        self.reply, self.calls, self.stats = reply, [], None

    def ask(self, prompt, schema, system, call):
        self.calls.append((prompt, schema, system, call))
        return self.reply


def test_beat_briefs_describe_each_beat(boarded2):
    p = StoryProject.load(boarded2)
    briefs = bsp.beat_briefs(p)
    board = p.storyboard()
    assert len(briefs) == len(board.beats)
    first_image = next(b for b in board.beats if b.kind == "image")
    line = next(x for x in briefs if x.startswith(first_image.id))
    assert "image" in line and first_image.picture[:20] in line


def test_term_card_brief_shows_its_heading(boarded2):
    from storykit.models import Beat, Card, Storyboard

    class P:
        def storyboard(self):
            return Storyboard(script_hash="x", beats=[
                Beat(id="b001", kind="card", card=Card(type="term", heading="Siege engine", body="A machine."))])

        def cast(self):
            return {}

    [line] = bsp.beat_briefs(P())
    assert line == "b001 | card | term: Siege engine"


def test_claude_planner_parses_and_skips_bad_items(boarded2):
    p = StoryProject.load(boarded2)
    reply = {"ambience": [{"id": "a01", "first": "b002", "last": "b003", "prompt": "wind"},
                          {"id": "bad", "first": "b002", "last": "b003", "prompt": "x"}],
             "effects": [{"id": "e01", "beat": "b002", "at": 0.5, "seconds": 3, "prompt": "door"}]}
    stub = Stub(reply)
    plan, notes = bsp.ClaudeSoundPlanner(stub).plan(p.story, ["b002 | image | x"])
    assert [c.id for c in plan.ambience] == ["a01"] and plan.effects[0].at == 0.5
    assert any("bad" in n for n in notes)
    prompt, schema, system, call = stub.calls[0]
    assert schema is bsp.SOUND_PLAN_SCHEMA and system == bsp.SOUND_PLAN_SYSTEM
    assert (call.kind, call.shot_id) == ("sound_plan", "-") and "b002 | image | x" in prompt
    for phrase in ("no music", "speech", "sparingly"):
        assert phrase in system


def test_unusable_reply_is_a_brain_error(boarded2):
    p = StoryProject.load(boarded2)
    with pytest.raises(BrainError):
        bsp.ClaudeSoundPlanner(Stub({"nope": 1})).plan(p.story, [])


def test_fake_planner_and_draft(boarded2):
    p = StoryProject.load(boarded2)
    plan, notes = bsp.draft_plan(p, bsp.FakeSoundPlanner())
    images = [b.id for b in p.storyboard().beats if b.kind == "image"]
    assert len(plan.ambience) == 1 and plan.ambience[0].first == images[0] and plan.ambience[0].last == images[-1]
    assert len(plan.effects) == 1 and plan.effects[0].beat == images[0]
    assert notes == []


def test_plan_new_beats_briefs_only_new_beats_and_lists_existing(boarded2):
    from storykit.brain.sound_plan import plan_new_beats
    from storykit.project import StoryProject
    from storykit.sound.plan import AmbienceCue, SoundPlan, load_plan, save_plan
    p = StoryProject.load(boarded2)
    ids = [b.id for b in p.storyboard().beats if b.kind == "image"]
    save_plan(p, SoundPlan(ambience=[AmbienceCue(id="a01", first=ids[0], last=ids[0], prompt="wind")],
                           planned=[ids[0]]))
    seen = {}

    class Spy:
        name = "spy"

        def plan(self, story, briefs, existing=None):
            seen.update(briefs=briefs, existing=existing)
            return SoundPlan(), []
    merged, notes = plan_new_beats(p, Spy())
    assert all(not b.startswith(ids[0] + " ") for b in seen["briefs"]) and len(seen["briefs"]) >= 1
    assert seen["existing"] == [f"a01 {ids[0]}–{ids[0]}: wind"]
    assert merged.planned == [b.id for b in p.storyboard().beats]
    assert load_plan(p) == merged                                  # saved
    assert plan_new_beats(p, Spy()) is None


def test_plan_new_beats_refuses_when_sound_yaml_changed_while_planning(boarded2):
    from storykit.brain.sound_plan import FakeSoundPlanner, plan_new_beats
    from storykit.project import StoryError
    from storykit.sound.plan import AmbienceCue, load_plan, save_plan
    p = StoryProject.load(boarded2)
    ids = [b.id for b in p.storyboard().beats if b.kind == "image"]
    save_plan(p, SoundPlan(ambience=[AmbienceCue(id="a01", first=ids[0], last=ids[0], prompt="wind")],
                           planned=[ids[0]]))

    class Editing(FakeSoundPlanner):
        """The user edits a cue in the studio while the brain is thinking."""

        def plan(self, story, briefs, existing=None):
            save_plan(p, SoundPlan(ambience=[AmbienceCue(id="a01", first=ids[0], last=ids[0], prompt="rain")],
                                   planned=[ids[0]]))
            return super().plan(story, briefs, existing)
    with pytest.raises(StoryError, match="sound.yaml changed while planning — run it again"):
        plan_new_beats(p, Editing())
    plan = load_plan(p)
    assert [c.prompt for c in plan.ambience] == ["rain"] and plan.planned == [ids[0]]
