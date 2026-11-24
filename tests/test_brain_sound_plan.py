from pathlib import Path

import pytest

from filmkit.brain import BrainError
from filmkit.brain.sound_plan import (AMBIENCE_SCHEMA, EFFECTS_SCHEMA, ClaudeFilmSoundPlanner, EffectDraft,
                                      FakeFilmSoundPlanner, ShotBrief)


class Stub:
    def __init__(self, reply):
        self.reply, self.calls = reply, []

    def ask(self, prompt, schema, system, call):
        self.calls.append((prompt, schema, system, call))
        return self.reply


def _brief(i, frames=()):
    return ShotBrief(id=f"s01_sh0{i}", scene="s01", length_s=3.0, action="Tom runs", camera="wide",
                     characters=["Tom"], location="Cottage — a stone cottage", dialogue="Look!" if i == 2 else None,
                     frames=list(frames))


def test_effects_prompt_lists_frames_with_timestamps_and_parses():
    stub = Stub({"effects": [{"shot": "s01_sh01", "at": 1.25, "seconds": 2, "prompt": "running steps"}]})
    got = ClaudeFilmSoundPlanner(stub).effects("Film", "flat 2D", "s01",
                                              [_brief(1, [("0.00s", Path("/f/f00_0.00s.jpg")),
                                                          ("1.25s", Path("/f/f01_1.25s.jpg"))]), _brief(2)])
    assert got == [EffectDraft("s01_sh01", 1.25, 2.0, "running steps")]
    prompt, schema, system, call = stub.calls[0]
    assert schema is EFFECTS_SCHEMA and call.kind == "sound_effects" and call.shot_id == "s01"
    assert "1.25s: /f/f01_1.25s.jpg" in prompt and "Read" in system
    assert "dialogue (voiced separately): Look!" in prompt


def test_ambience_prompt_and_bad_reply():
    stub = Stub({"ambience": [{"first": "s01_sh01", "last": "s01_sh02", "prompt": "birds"}]})
    got = ClaudeFilmSoundPlanner(stub).ambience("Film", "flat 2D", [_brief(1), _brief(2)])
    assert got[0].first == "s01_sh01" and stub.calls[0][1] is AMBIENCE_SCHEMA
    assert "Cottage — a stone cottage" in stub.calls[0][0]
    with pytest.raises(BrainError):
        ClaudeFilmSoundPlanner(Stub({"nope": 1})).ambience("Film", "", [_brief(1)])


def test_items_with_wrong_types_are_skipped():
    stub = Stub({"effects": [{"shot": "s01_sh01", "at": "soon", "seconds": 2, "prompt": "x"},
                             {"shot": "s01_sh01", "at": 0.2, "seconds": 2, "prompt": "tap"}]})
    assert len(ClaudeFilmSoundPlanner(stub).effects("F", "", "s01", [_brief(1)])) == 1


def test_fake_planner():
    f = FakeFilmSoundPlanner()
    (a,) = f.ambience("F", "", [_brief(1), _brief(2)])
    assert (a.first, a.last) == ("s01_sh01", "s01_sh02")
    (e,) = f.effects("F", "", "s01", [_brief(1), _brief(2)])
    assert (e.shot, e.at, e.seconds) == ("s01_sh01", 0.5, 2.0)


def test_prompts_ask_for_heard_sounds_only():
    from filmkit.brain.sound_plan import AMBIENCE_SYSTEM, EFFECTS_SYSTEM
    for system in (AMBIENCE_SYSTEM, EFFECTS_SYSTEM):
        assert "never write what is absent" in system and "with no music" not in system
