from __future__ import annotations

import pytest

from storykit.models import Beat, Card, SoundConfig, Story, Storyboard
from storykit.project import StoryError
from storykit.sound import plan as sp
from storykit.timeline import PlacedBeat, Timeline


def _board(kinds="ciiiiiiii"):
    beats = []
    for n, k in enumerate(kinds, 1):
        if k == "c":
            beats.append(Beat(id=f"b{n:03d}", kind="card", card=Card(type="title", title="T")))
        else:
            beats.append(Beat(id=f"b{n:03d}", kind="image", picture="a place", hold=2.0))
    return Storyboard(script_hash="h", beats=beats)


def _timeline(board, length=4.0):
    return Timeline(beats=[PlacedBeat(b, n * length, (n + 1) * length, [], None)
                           for n, b in enumerate(board.beats)], total=len(board.beats) * length)


A1 = sp.AmbienceCue(id="a01", first="b002", last="b004", prompt="wind")
A2 = sp.AmbienceCue(id="a02", first="b005", last="b009", prompt="crowd murmur")
E1 = sp.EffectCue(id="e01", beat="b003", at=1.0, seconds=4, prompt="door slam")


def test_defaults():
    s = Story(title="T").sound
    assert s == SoundConfig() and s.enabled and s.runtime == "~/stable-audio-3" and s.candidates == 2
    assert (s.ambience_lufs, s.effect_lufs, s.duck_db, s.max_words, s.gap_s) == (-34, -28, 6, 2, 3)


def test_a_valid_plan_has_no_problems():
    assert sp.plan_problems(sp.SoundPlan(ambience=[A1, A2], effects=[E1]), _board()) == []


@pytest.mark.parametrize("plan, problem", [
    (sp.SoundPlan(ambience=[A1, A1.model_copy(update={"first": "b006", "last": "b007"})]), "duplicate id a01"),
    (sp.SoundPlan(ambience=[A1.model_copy(update={"last": "b099"})]), "a01: unknown beat b099"),
    (sp.SoundPlan(ambience=[A1.model_copy(update={"first": "b004", "last": "b002"})]), "a01: b004 comes after b002"),
    (sp.SoundPlan(ambience=[A1, A2.model_copy(update={"first": "b004"})]), "a02 overlaps a01"),
    (sp.SoundPlan(effects=[E1.model_copy(update={"beat": "b001"})]), "e01: b001 is a card"),
    (sp.SoundPlan(effects=[E1.model_copy(update={"beat": "b077"})]), "e01: unknown beat b077"),
])
def test_plan_problems(plan, problem):
    assert any(problem in p for p in sp.plan_problems(plan, _board())), sp.plan_problems(plan, _board())


def test_field_validation():
    with pytest.raises(ValueError):
        sp.EffectCue(id="e01", beat="b003", seconds=11, prompt="x")
    with pytest.raises(ValueError):
        sp.EffectCue(id="e01", beat="b003", seconds=2, prompt="   ")
    with pytest.raises(ValueError):
        sp.AmbienceCue(id="x01", first="b002", last="b003", prompt="x")


def test_load_write_and_picks(make_story):
    p = make_story()
    assert sp.load_plan(p) is None and sp.load_picks(p) == {}
    assert sp.write_plan_if_absent(p, sp.SoundPlan(ambience=[A1], effects=[E1]))
    assert not sp.write_plan_if_absent(p, sp.SoundPlan())
    assert sp.load_plan(p) == sp.SoundPlan(ambience=[A1], effects=[E1])
    text = sp.plan_path(p).read_text()
    assert "first: b002" in text and "seconds: 4" in text
    sp.set_pick(p, "e01", "x002")
    assert sp.load_picks(p) == {"e01": "x002"}
    sp.plan_path(p).write_text("effects:\n  - id: e01\n    beat: b003\n    seconds: 40\n    prompt: x\n")
    with pytest.raises(StoryError, match="sound.yaml: e01: seconds"):
        sp.load_plan(p)


def test_cap_and_tidy_draft():
    board = _board("ciiiiiiiii")                       # 9 image beats -> cap 3
    assert sp.effect_cap(board) == 3 and sp.effect_cap(_board("ci")) == 1
    effects = [sp.EffectCue(id=f"e{n:02d}", beat=f"b{n + 1:03d}", seconds=2, prompt="x") for n in range(1, 6)]
    bad = [sp.EffectCue(id="e09", beat="b001", seconds=2, prompt="on a card"),
           sp.AmbienceCue(id="a02", first="b003", last="b005", prompt="overlaps")]
    plan, notes = sp.tidy_draft(sp.SoundPlan(ambience=[A1, bad[1]], effects=[bad[0], *effects]), board)
    assert [c.id for c in plan.ambience] == ["a01"]
    assert [c.id for c in plan.effects] == ["e01", "e02", "e03"]
    assert any("a02" in n for n in notes) and any("e09" in n for n in notes) and any("cap" in n for n in notes)


def test_windows_and_effect_times():
    board = _board()
    tl = _timeline(board)                              # beat n starts at (n-1)*4
    assert sp.ambience_window(tl, A1) == (4.0, 16.0)
    assert sp.effect_time(tl, E1) == pytest.approx(9.0)
    late = E1.model_copy(update={"at": 30.0})
    assert sp.effect_time(tl, late) == pytest.approx(8.0 + 4.0 - 0.05)
    assert sp.ambience_window(tl, A1.model_copy(update={"last": "b099"})) is None
    assert sp.effect_time(tl, E1.model_copy(update={"beat": "b099"})) is None


def test_unplanned_and_save_plan(make_story):
    from storykit.models import Beat, Line, Storyboard
    from storykit.sound.plan import SoundPlan, load_plan, save_plan, unplanned
    board = Storyboard(script_hash="h", beats=[Beat(id=b, kind="image", units=["u001"], picture="p",
                                                    lines=[Line(speaker="narrator", text="x")])
                                               for b in ("b001", "b002", "b003")])
    assert unplanned(SoundPlan(), board) == []
    assert unplanned(SoundPlan(planned=["b002"]), board) == ["b001", "b003"]
    p = make_story()
    save_plan(p, SoundPlan(planned=["b001"]))
    save_plan(p, SoundPlan(planned=["b002"]))
    assert load_plan(p).planned == ["b002"]


def _image_board(n):
    from storykit.models import Beat, Line, Storyboard
    return Storyboard(script_hash="h", beats=[Beat(id=f"b{i:03d}", kind="image", units=["u001"], picture="p",
                                                   lines=[Line(speaker="narrator", text="x")])
                                              for i in range(1, n + 1)])


def test_merge_new_cues_renumbers_and_respects_existing():
    from storykit.sound.plan import AmbienceCue, EffectCue, SoundPlan, merge_new_cues
    board = _image_board(8)                                       # effect cap 2
    plan = SoundPlan(ambience=[AmbienceCue(id="a01", first="b001", last="b003", prompt="wind")],
                     effects=[EffectCue(id="e01", beat="b002", seconds=2, prompt="knock")], planned=["b001", "b002"])
    new = SoundPlan(ambience=[AmbienceCue(id="a01", first="b003", last="b004", prompt="overlaps"),
                              AmbienceCue(id="a02", first="b006", last="b007", prompt="rain")],
                    effects=[EffectCue(id="e01", beat="b006", seconds=2, prompt="door"),
                             EffectCue(id="e02", beat="b007", seconds=2, prompt="one too many")])
    merged, notes = merge_new_cues(plan, new, board)
    assert [(a.id, a.first, a.prompt) for a in merged.ambience] == [("a01", "b001", "wind"), ("a02", "b006", "rain")]
    assert [(e.id, e.beat) for e in merged.effects] == [("e01", "b002"), ("e02", "b006")]
    assert merged.planned == [b.id for b in board.beats]
    assert len(notes) == 2
