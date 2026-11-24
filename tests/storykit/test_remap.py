from storykit.chapters import ChapterPair, Pairing
from storykit.models import Beat, Card, Line, Storyboard
from storykit.music.plan import MusicCue, MusicPlan
from storykit.remap import remap_music, remap_sound
from storykit.sound.plan import AmbienceCue, EffectCue, SoundPlan


def beats(*ids, cards=()):
    out = []
    for bid in ids:
        if bid in cards:
            out.append(Beat(id=bid, kind="card", units=["u001"], card=Card(type="chapter", title="X")))
        else:
            out.append(Beat(id=bid, kind="image", units=["u001"], picture="p",
                            lines=[Line(speaker="narrator", text=bid)]))
    return Storyboard(script_hash="h", beats=out)


def amb(cid, first, last):
    return AmbienceCue(id=cid, first=first, last=last, prompt="room tone")


def eff(cid, beat, at=1.5):
    return EffectCue(id=cid, beat=beat, at=at, seconds=2, prompt="a knock")


def test_effects_follow_their_beat_or_drop():
    old, new = beats("b001", "b002", "b003"), beats("b001", "b002", "b003", "b004", cards=("b001",))
    plan = SoundPlan(effects=[eff("e01", "b002", at=3.0), eff("e02", "b003"), eff("e03", "b001")])
    r = remap_sound(plan, {"e01": "x001", "e02": "x002"}, old, new, {"b002": "b004", "b001": "b001"})
    assert [(e.id, e.beat, e.at) for e in r.plan.effects] == [("e01", "b004", 3.0)]
    assert r.dropped == ["e02", "e03"]                   # unmapped, and now on a card
    assert r.picks == {"e01": "x001"}


def test_ambience_shrinks_to_mapped_beats_and_drops_when_none():
    old, new = beats("b001", "b002", "b003", "b004"), beats("b001", "b002", "b003")
    plan = SoundPlan(ambience=[amb("a01", "b001", "b003"), amb("a02", "b004", "b004")])
    r = remap_sound(plan, {}, old, new, {"b002": "b001", "b003": "b002"})
    assert [(a.id, a.first, a.last) for a in r.plan.ambience] == [("a01", "b001", "b002")]
    assert r.dropped == ["a02"]


def test_overlapping_ambience_after_a_reorder_drops_the_later_one():
    old, new = beats("b001", "b002", "b003", "b004"), beats("b001", "b002", "b003", "b004")
    plan = SoundPlan(ambience=[amb("a01", "b001", "b002"), amb("a02", "b003", "b004")])
    r = remap_sound(plan, {}, old, new, {"b001": "b001", "b002": "b003", "b003": "b002", "b004": "b004"})
    assert [(a.id, a.first, a.last) for a in r.plan.ambience] == [("a01", "b001", "b003")]
    assert r.dropped == ["a02"]


def test_planned_beats_are_remapped():
    old, new = beats("b001", "b002"), beats("b001", "b002", "b003")
    r = remap_sound(SoundPlan(), {}, old, new, {"b001": "b002", "b002": "b003"})
    assert r.plan.planned == ["b002", "b003"]                 # None meant every old beat
    r = remap_sound(SoundPlan(planned=["b002"]), {}, old, new, {"b001": "b002", "b002": "b003"})
    assert r.plan.planned == ["b003"]


def cue(cid, chapter):
    return MusicCue(id=cid, chapter=chapter, tags="soft piano", bpm=80, key="D minor")


def test_music_follows_chapters_renumbers_and_removes():
    plan = MusicPlan(cues=[cue("c01", "One"), cue("c02", "Two"), cue("c03", "Three")])
    old_cues = [None, "c01", "c02", "c03"]                  # opening, One, Two, Three
    new_cues = [None, "c01", "c02", "c03"]                  # opening, Three, One again, Four
    pairing = Pairing([ChapterPair(0, 0, "reused"), ChapterPair(1, 3, "reused"), ChapterPair(2, 1, "paired"),
                       ChapterPair(3, None, "new")], removed=[2])
    r = remap_music(plan, {"c01": "m001", "c03": "m004", "c02": "m002"}, pairing, new_cues, old_cues,
                    ["", "Three", "One again", "Four"])
    assert [(c.id, c.chapter) for c in r.plan.cues] == [("c01", "Three"), ("c02", "One again")]
    assert r.renames == [("c03", "c01"), ("c01", "c02")]
    assert r.removed == ["c02"] and r.picks == {"c01": "m004", "c02": "m001"}
    assert r.removed_picks == {"c02": "m002"}
