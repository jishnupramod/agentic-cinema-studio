from __future__ import annotations

import threading
import time

import pytest
import yaml

from filmkit.editcore import EditBroken, EditConflict, EditInvalid
from filmkit.project import file_lock
from storykit import edit as ed
from storykit.models import Beat, Card, CastEntry, Line, Storyboard
from filmkit.project import atomic_write_text
from storykit.project import StoryError, StoryProject, _dump

from .test_report import done, done_template  # noqa: F401  (a finished story, copied per test)


def load(d):
    return StoryProject.load(d)


def board(d):
    return load(d).storyboard()


def first_beat(d, pred):
    return next(b for b in board(d).beats if pred(b))


def test_beat_paths():
    img = Beat(id="b001", kind="image", picture="x", lines=[Line(speaker="a", text="t"),
                                                           Line(speaker="b", text="u")])
    assert ed.beat_paths(img) == ["picture", "cast", "move", "overlay",
                                  "lines.1.speaker", "lines.1.text", "lines.2.speaker", "lines.2.text"]
    still = Beat(id="b002", kind="image", picture="x", hold=2.0)
    assert ed.beat_paths(still)[-1] == "hold"
    card = Beat(id="b003", kind="card", card=Card(type="term", heading="h"))
    assert ed.beat_paths(card) == ["card.title", "card.subtitle", "card.heading", "card.body"]


def test_line_text_edit_stales_that_line_only(done):  # noqa: F811
    p = load(done)
    beat = first_beat(done, lambda b: b.lines)
    old = beat.lines[0].text
    assert ed.story_stale(p) == {}
    r = ed.edit_beat(p, beat.id, {"lines.1.text": old + " Indeed."}, {"lines.1.text": old})
    assert r.changed == ["lines.1.text"]
    assert r.effects == [f"{beat.id}: line 1 is now stale (text, speaker or pronunciation changed)"]
    after = first_beat(done, lambda b: b.id == beat.id)
    assert after.lines[0].text == old + " Indeed." and after.lines[0].take == beat.lines[0].take
    r = ed.edit_beat(p, beat.id, {"lines.1.text": old}, {"lines.1.text": old + " Indeed."})
    assert r.effects == [f"{beat.id}: line 1 is fresh again"]


def test_pronounce_edit_stales_lines_using_the_word(done):  # noqa: F811
    p = load(done)
    r = ed.edit_settings(p, {"pronounce": {"fortress": "fort-ress"}}, {"pronounce": {}})
    st = ed.story_stale(load(done))
    assert st and all(k.split(": ")[1].startswith("line ") for k in st)
    assert sorted(r.effects) == sorted(f"{k} is now stale ({v})" for k, v in st.items())
    users = {f"{b.id}: line {n}" for b in board(done).beats for n, ln in enumerate(b.lines, 1)
             if "fortress" in ln.text.lower()}
    assert set(st) == users


def test_pronounce_word_in_no_line_warns(done):  # noqa: F811
    p = load(done)
    r = ed.edit_settings(p, {"pronounce": {"fortress": "fort-ress", "Fortress": "fort-ress", "zeppelin": "zep"}},
                         {"pronounce": {}})
    assert r.notes == ["'Fortress' isn't in any line (spelling and capitals must match) — nothing to re-voice",
                       "'zeppelin' isn't in any line (spelling and capitals must match) — nothing to re-voice"]
    # only words this edit added or changed are checked, and a word some line uses gets no note
    old = {"fortress": "fort-ress", "Fortress": "fort-ress", "zeppelin": "zep"}
    word = first_beat(done, lambda b: b.lines).lines[0].text.split()[0].strip(".,;:!?")
    r = ed.edit_settings(p, {"pronounce": {**old, word: "say it"}}, {"pronounce": old})
    assert r.notes == []


def test_picture_edit_stales_image(done):  # noqa: F811
    p = load(done)
    beat = first_beat(done, lambda b: b.kind == "image" and b.image)
    r = ed.edit_beat(p, beat.id, {"picture": beat.picture + ", at dusk"}, {"picture": beat.picture})
    assert r.effects == [f"{beat.id}: image is now stale (picture, cast, style or a sheet changed)"]
    assert first_beat(done, lambda b: b.id == beat.id).image == beat.image


def test_hold_only_for_lineless_image_beats(make_story):
    p = make_story()
    p.save_storyboard(Storyboard(script_hash="h", beats=[
        Beat(id="b001", kind="image", picture="a", hold=2.0),
        Beat(id="b002", kind="image", picture="b", lines=[Line(speaker="n", text="hi")])]))
    with pytest.raises(EditInvalid) as e:
        ed.edit_beat(p, "b002", {"hold": 3.0}, {"hold": None})
    assert e.value.fields == {"hold": "can't be edited"}
    with pytest.raises(EditInvalid) as e:
        ed.edit_beat(p, "b001", {"hold": 0}, {"hold": 2.0})
    assert "hold" in e.value.fields
    assert ed.edit_beat(p, "b001", {"hold": 4.5}, {"hold": 2.0}).changed == ["hold"]
    assert p.storyboard().beats[0].hold == 4.5


def test_unknown_cast_and_place_speaker_rejected(make_story):
    p = make_story()
    for cid, kind in (("tom", "character"), ("fort", "place"), ("narrator", "voice")):
        p.write_cast_if_absent(cid, CastEntry(kind=kind, name=cid.title()))
    p.save_storyboard(Storyboard(script_hash="h", beats=[
        Beat(id="b001", kind="image", picture="a", cast=["tom"], lines=[Line(speaker="narrator", text="hi")])]))
    with pytest.raises(EditInvalid) as e:
        ed.edit_beat(p, "b001", {"cast": ["nobody"]}, {"cast": ["tom"]})
    assert e.value.fields == {"cast": "unknown cast entry 'nobody'"}
    with pytest.raises(EditInvalid) as e:
        ed.edit_beat(p, "b001", {"cast": ["tom", "fort", "narrator", "x"]}, {"cast": ["tom"]})
    assert "cast" in e.value.fields
    with pytest.raises(EditInvalid) as e:
        ed.edit_beat(p, "b001", {"lines.1.speaker": "fort"}, {"lines.1.speaker": "narrator"})
    assert e.value.fields == {"lines.1.speaker": "'fort' is a place and cannot speak"}
    with pytest.raises(EditInvalid) as e:
        ed.edit_beat(p, "b001", {"lines.1.speaker": "ghost"}, {"lines.1.speaker": "narrator"})
    assert "lines.1.speaker" in e.value.fields
    with pytest.raises(EditInvalid) as e:
        ed.edit_beat(p, "b001", {"lines.1.text": "  "}, {"lines.1.text": "hi"})
    assert e.value.fields == {"lines.1.text": "can't be empty"}
    assert ed.edit_beat(p, "b001", {"lines.1.speaker": "tom"}, {"lines.1.speaker": "narrator"}).changed \
        == ["lines.1.speaker"]


def test_overlay_blank_becomes_none_and_card_edit(done):  # noqa: F811
    p = load(done)
    beat = first_beat(done, lambda b: b.kind == "image" and b.overlay)
    ed.edit_beat(p, beat.id, {"overlay": "1453"}, {"overlay": beat.overlay})
    assert first_beat(done, lambda b: b.id == beat.id).overlay == "1453"
    ed.edit_beat(p, beat.id, {"overlay": ""}, {"overlay": "1453"})
    assert first_beat(done, lambda b: b.id == beat.id).overlay is None
    card = first_beat(done, lambda b: b.kind == "card" and b.card.type in ("title", "chapter"))
    with pytest.raises(EditInvalid) as e:
        ed.edit_beat(p, card.id, {"card.title": ""}, {"card.title": card.card.title})
    assert "card.title" in e.value.fields


def test_music_cue_key_must_be_in_KEYS(done):  # noqa: F811
    p = load(done)
    cue = yaml.safe_load((done / "music.yaml").read_text())["cues"][0]
    with pytest.raises(EditInvalid) as e:
        ed.edit_music_cue(p, cue["id"], {"key": "H flat"}, {"key": cue["key"]})
    assert "key" in e.value.fields
    for bad in (39, 201):
        with pytest.raises(EditInvalid) as e:
            ed.edit_music_cue(p, cue["id"], {"bpm": bad}, {"bpm": cue["bpm"]})
        assert "bpm" in e.value.fields
    with pytest.raises(EditInvalid):
        ed.edit_music_cue(p, cue["id"], {"tags": " "}, {"tags": cue["tags"]})
    r = ed.edit_music_cue(p, cue["id"], {"tags": cue["tags"] + ", slow"}, {"tags": cue["tags"]})
    assert r.effects == [f"{cue['id']}: music is now stale (tags, bpm, key or chapter length changed)"]
    with pytest.raises(StoryError):
        ed.edit_music_cue(p, "c99", {"bpm": 90}, {"bpm": 1})


def _sound_story(make_story, plan):
    p = make_story(sound={"enabled": True})
    beats = [Beat(id="b001", kind="card", card=Card(type="title", title="T"))]
    beats += [Beat(id=f"b{n:03d}", kind="image", picture="a place", hold=2.0) for n in range(2, 8)]
    p.save_storyboard(Storyboard(script_hash="h", beats=beats))
    (p.root / "sound.yaml").write_text(yaml.safe_dump(plan, sort_keys=False))
    return p


PLAN = {"ambience": [{"id": "a01", "first": "b002", "last": "b003", "prompt": "wind"},
                     {"id": "a02", "first": "b005", "last": "b006", "prompt": "crowd"}],
        "effects": [{"id": "e01", "beat": "b004", "at": 1.0, "seconds": 3, "prompt": "door"}]}


def test_sound_span_order_checked(make_story):
    p = _sound_story(make_story, PLAN)
    with pytest.raises(EditInvalid) as e:
        ed.edit_sound_cue(p, "a01", {"first": "b004"}, {"first": "b002"})
    assert e.value.fields == {"first": "comes before first"}
    with pytest.raises(EditInvalid) as e:
        ed.edit_sound_cue(p, "a01", {"last": "b099"}, {"last": "b003"})
    assert e.value.fields == {"last": "unknown beat 'b099'"}
    with pytest.raises(EditInvalid) as e:  # overlaps a02
        ed.edit_sound_cue(p, "a01", {"last": "b005"}, {"last": "b003"})
    assert "overlaps" in e.value.fields["last"]
    with pytest.raises(EditInvalid) as e:  # a card
        ed.edit_sound_cue(p, "e01", {"beat": "b001"}, {"beat": "b004"})
    assert "card" in e.value.fields["beat"]
    with pytest.raises(EditInvalid):
        ed.edit_sound_cue(p, "e01", {"seconds": 11}, {"seconds": 3})
    assert yaml.safe_load((p.root / "sound.yaml").read_text()) == PLAN
    assert ed.edit_sound_cue(p, "a01", {"last": "b004"}, {"last": "b003"}).changed == ["last"]


def test_sound_edit_tolerates_preexisting_problems_and_vanished_beats(make_story):
    plan = yaml.safe_load(yaml.safe_dump(PLAN))
    plan["ambience"][1]["last"] = "b099"  # a beat that no longer exists, in an unrelated cue
    p = _sound_story(make_story, plan)
    assert ed.edit_sound_cue(p, "e01", {"prompt": "slam"}, {"prompt": "door"}).changed == ["prompt"]
    # editing only `first` of a span whose end vanished must not crash
    assert ed.edit_sound_cue(p, "a02", {"first": "b006"}, {"first": "b005"}).changed == ["first"]
    with pytest.raises(StoryError):
        ed.edit_sound_cue(p, "a09", {"prompt": "x"}, {"prompt": "y"})


def test_cast_description_note(done):  # noqa: F811
    p = load(done)
    cid, entry = next((c, e) for c, e in p.cast().items() if e.sheet)
    r = ed.edit_cast(p, cid, {"description": entry.description + " tall"}, {"description": entry.description})
    assert r.notes == [f"{entry.name}'s sheet was drawn from the old description — redraw it in Cast if it no "
                       f"longer matches"]
    assert load(done).cast()[cid].sheet == entry.sheet
    with pytest.raises(EditInvalid) as e:
        ed.edit_cast(p, cid, {"name": ""}, {"name": entry.name})
    assert e.value.fields == {"name": "can't be empty"}
    with pytest.raises(StoryError):
        ed.edit_cast(p, "nobody", {"name": "x"}, {"name": "y"})


def test_settings_edit_keeps_other_story_yaml_keys(make_story):
    p = make_story(style="old style", pace="dense", images={"takes_per_beat": 2})
    f = p.root / "story.yaml"
    f.write_text(f.read_text() + "negative: blurry\n")
    ed.edit_settings(p, {"style": "ink wash"}, {"style": "old style"})
    data = yaml.safe_load(f.read_text())
    assert data == {"title": "Test Story", "style": "ink wash", "pace": "dense",
                    "images": {"takes_per_beat": 2}, "negative": "blurry"}
    assert list(data) == ["title", "style", "pace", "images", "negative"]
    for bad in ({"a": ""}, {"": "a"}, {"a": 1}, ["x"]):
        with pytest.raises(EditInvalid) as e:
            ed.edit_settings(p, {"pronounce": bad}, {"pronounce": {}})
        assert "pronounce" in e.value.fields
    ed.edit_settings(p, {"pronounce": {"Hisarı": "hih-sah-ruh"}}, {"pronounce": {}})
    assert yaml.safe_load(f.read_text())["pronounce"] == {"Hisarı": "hih-sah-ruh"}


def test_edit_keeps_a_concurrent_pick(done):  # noqa: F811
    p = load(done)
    beat = first_beat(done, lambda b: b.kind == "image" and b.lines)
    held, release, finished = threading.Event(), threading.Event(), threading.Event()

    def pick():  # a pick's read-modify-write, done entirely while holding the board lock
        with file_lock(done / "storyboard.yaml"):
            held.set()
            b = p.storyboard()
            next(x for x in b.beats if x.id == beat.id).lines[0].take = "t099"
            release.wait(5)
            atomic_write_text(done / "storyboard.yaml", _dump(b))

    def edit():
        ed.edit_beat(p, beat.id, {"picture": "new picture"}, {"picture": beat.picture})
        finished.set()

    t = threading.Thread(target=pick)
    t.start()
    held.wait(5)
    t2 = threading.Thread(target=edit)
    t2.start()
    time.sleep(0.4)
    assert not finished.is_set()
    release.set()
    t.join(5)
    t2.join(5)
    assert finished.is_set()
    after = first_beat(done, lambda b: b.id == beat.id)
    assert after.lines[0].take == "t099" and after.picture == "new picture"


def test_conflict_and_noop(done):  # noqa: F811
    p = load(done)
    beat = first_beat(done, lambda b: b.kind == "image" and b.lines)
    raw = (done / "storyboard.yaml").read_bytes()
    with pytest.raises(EditConflict) as e:
        ed.edit_beat(p, beat.id, {"picture": "new"}, {"picture": "something else"})
    assert e.value.current == {"picture": beat.picture} and str(e.value) == "changed on disk since you opened it"
    assert (done / "storyboard.yaml").read_bytes() == raw
    m = (done / "storyboard.yaml").stat().st_mtime_ns
    r = ed.edit_beat(p, beat.id, {"picture": beat.picture}, {"picture": beat.picture})
    assert (r.changed, r.effects, r.notes) == ([], [], [])
    assert (done / "storyboard.yaml").stat().st_mtime_ns == m
    with pytest.raises(StoryError):
        ed.edit_beat(p, "b999", {"picture": "x"}, {"picture": "y"})
    with pytest.raises(EditInvalid):
        ed.edit_beat(p, beat.id, {"image": "i001"}, {"image": beat.image})
    cfg = (done / "story.yaml").read_bytes()
    r = ed.edit_settings(p, {"style": p.story.style}, {"style": p.story.style})
    assert r.changed == [] and (done / "story.yaml").read_bytes() == cfg
    with pytest.raises(EditConflict):
        ed.edit_settings(p, {"style": "a"}, {"style": "zzz"})
    (done / "story.yaml").write_text("title: [unclosed\n")
    with pytest.raises(EditBroken):
        ed.edit_settings(p, {"style": "a"}, {"style": ""})
