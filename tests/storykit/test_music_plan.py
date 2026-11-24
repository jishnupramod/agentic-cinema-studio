import pytest
from pydantic import ValidationError

from storykit.models import Beat, Card
from storykit.music.plan import (
    CROSS_S, KEYS, CueSpan, MusicCue, MusicPlan, bed_need, covers, cue_spans, load_picks, load_plan,
    picks_path, plan_path, plan_problems, set_pick, write_plan_if_absent,
)
from storykit.project import StoryError
from storykit.timeline import PlacedBeat, Timeline


def card(i, type_, title, start, end):
    return PlacedBeat(beat=Beat(id=f"b{i:03d}", kind="card", card=Card(type=type_, title=title)),
                      start=start, end=end, lines=[], image=None)


def img(i, start, end):
    return PlacedBeat(beat=Beat(id=f"b{i:03d}", kind="image", picture="x", hold=1.0),
                      start=start, end=end, lines=[], image=None)


def cue(id="c01", **kw):
    return MusicCue(id=id, tags="ambient", bpm=80, key="C major", **kw)


def test_keys():
    assert len(KEYS) == 34
    majors = ["C", "C#", "Db", "D", "D#", "Eb", "E", "F", "F#", "Gb", "G", "G#", "Ab", "A", "A#", "Bb", "B"]
    assert KEYS == tuple(f"{n} major" for n in majors) + tuple(f"{n} minor" for n in majors)


def test_cue_validation():
    assert cue().chapter == ""
    for bad in ({"id": "c1"}, {"id": "x01"}, {"tags": ""}, {"bpm": 39}, {"bpm": 201}, {"key": "H major"}):
        args = {"id": "c01", "tags": "a", "bpm": 80, "key": "C major", **bad}
        with pytest.raises(ValidationError):
            MusicCue(**args)


def test_duplicate_ids_rejected():
    with pytest.raises(ValidationError):
        MusicPlan(cues=[cue("c01"), cue("c01")])


def test_spans_no_chapters():
    tl = Timeline(beats=[card(1, "title", "T", 0, 3), img(2, 3, 9)], total=9.0)
    assert cue_spans(tl) == [CueSpan("c01", "", 0.0, 9.0)]
    assert cue_spans(tl)[0].length == 9.0


def test_spans_title_and_chapters():
    tl = Timeline(beats=[card(1, "title", "T", 0, 3), card(2, "chapter", "A", 3, 5), img(3, 5, 10),
                         card(4, "chapter", "B", 10, 12), img(5, 12, 20)], total=20.0)
    assert cue_spans(tl) == [CueSpan("c01", "A", 0.0, 10.0, first=True, last=False),
                             CueSpan("c02", "B", 10.0, 20.0, first=False, last=True)]


def test_spans_know_first_and_last():
    tl = Timeline(beats=[card(1, "chapter", "A", 0, 2), img(2, 2, 6), card(3, "chapter", "B", 6, 8), img(4, 8, 12),
                         card(5, "chapter", "C", 12, 14), img(6, 14, 20)], total=20.0)
    assert [(s.id, s.first, s.last) for s in cue_spans(tl)] == [
        ("c01", True, False), ("c02", False, False), ("c03", False, True)]


def test_bed_need_adds_half_a_crossfade_per_neighbour():
    assert CROSS_S == 2.0
    assert bed_need(CueSpan("c01", "", 0.0, 9.0)) == 9.0  # alone: no neighbours
    assert bed_need(CueSpan("c01", "", 0.0, 6.0, last=False)) == 7.0
    assert bed_need(CueSpan("c02", "", 6.0, 12.0, first=False, last=False)) == 8.0
    assert bed_need(CueSpan("c03", "", 12.0, 18.0, first=False)) == 7.0
    middle = CueSpan("c02", "", 6.0, 12.0, first=False, last=False)
    assert not covers(6.0, middle) and not covers(7.9, middle) and not covers(None, middle)
    assert covers(8.0, middle) and covers(7.99, middle)  # a centisecond reading of an exact bed still fits


def test_spans_first_beat_chapter():
    tl = Timeline(beats=[card(1, "chapter", "A", 0, 2), img(2, 2, 6)], total=6.0)
    assert cue_spans(tl) == [CueSpan("c01", "A", 0.0, 6.0)]


def test_plan_problems():
    spans = [CueSpan("c01", "A", 0, 10), CueSpan("c02", "B", 10, 20)]
    plan = MusicPlan(cues=[cue("c01"), cue("c05")])
    assert plan_problems(plan, spans) == [
        "music.yaml: no cue for c02 (B)", "music.yaml: cue c05 has no chapter in the story"]
    assert plan_problems(MusicPlan(cues=[cue("c01"), cue("c02")]), spans) == []


def test_picks_round_trip(make_story):
    p = make_story()
    assert load_picks(p) == {}
    set_pick(p, "c02", "m001")
    set_pick(p, "c01", "m003")
    set_pick(p, "c02", "m002")
    assert load_picks(p) == {"c01": "m003", "c02": "m002"}
    assert list(load_picks(p)) == ["c01", "c02"]
    assert picks_path(p) == p.root / "music" / "picks.yaml"


def test_plan_files(make_story):
    p = make_story()
    assert plan_path(p) == p.root / "music.yaml"
    assert load_plan(p) is None
    plan = MusicPlan(cues=[cue("c01", chapter="A")])
    assert write_plan_if_absent(p, plan) is True
    assert load_plan(p) == plan
    assert write_plan_if_absent(p, MusicPlan(cues=[cue("c02")])) is False
    assert load_plan(p) == plan


def test_invalid_plan_names_path(make_story):
    p = make_story()
    plan_path(p).write_text("cues: [", encoding="utf-8")
    with pytest.raises(StoryError, match="music.yaml"):
        load_plan(p)
    plan_path(p).write_text("cues:\n- id: bad\n", encoding="utf-8")
    with pytest.raises(StoryError, match="music.yaml"):
        load_plan(p)


def test_plan_errors_are_named_by_cue_and_all_listed(make_story):
    p = make_story()
    plan_path(p).write_text("cues:\n- id: c01\n  tags: calm\n  bpm: 80\n  key: C major\n"
                            "- id: c02\n  tags: ''\n  bpm: 300\n  key: H major\n", encoding="utf-8")
    with pytest.raises(StoryError) as e:
        load_plan(p)
    lines = str(e.value).splitlines()
    assert len(lines) == 3 and all(ln.startswith("music.yaml: c02: ") for ln in lines)
    assert lines[0].startswith("music.yaml: c02: tags: ") and lines[1].startswith("music.yaml: c02: bpm: ")
    assert lines[2].startswith("music.yaml: c02: key: key must be one of: C major")
    plan_path(p).write_text("cues:\n- tags: calm\n  bpm: 80\n  key: C major\n", encoding="utf-8")
    with pytest.raises(StoryError, match=r"^music.yaml: cue 1: id: Field required$"):
        load_plan(p)


def test_missing_spans_and_save_plan(make_story):
    from storykit.music.plan import CueSpan, MusicCue, MusicPlan, load_plan, missing_spans, save_plan
    spans = [CueSpan("c01", "One", 0, 10), CueSpan("c02", "Two", 10, 20)]
    plan = MusicPlan(cues=[MusicCue(id="c01", chapter="One", tags="t", bpm=80, key="D minor")])
    assert [s.id for s in missing_spans(plan, spans)] == ["c02"]
    p = make_story()
    save_plan(p, plan)
    assert load_plan(p) == plan
