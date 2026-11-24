from __future__ import annotations

import pytest
from PIL import Image

from filmkit.audio.backend import FakeVoiceBackend
from filmkit.audio.voices import VoiceSpec, load_voice_at, save_voice_at
from filmkit.backends import BackendError
from filmkit.backends.fake import FakeBackend
from filmkit.brain.voices import FakeVoiceDrafter
from storykit.cast import (STORY_HINTS, approve_sheet, audition_voice, blank_descriptions, cast_problems,
                           draft_voice_specs, make_sheets, needed_cast, sheet_prompt, sheet_ready, speaker_lines, user_refs,
                           voice_ready)
from storykit.models import Beat, CastEntry, Line, SheetTake, Storyboard
from storykit.project import StoryError

from .conftest import png


def board(*beats):
    return Storyboard(script_hash="h", beats=list(beats))


def image_beat(bid, cast, lines=()):
    return Beat(id=bid, kind="image", picture="a picture", cast=list(cast),
                lines=[Line(speaker=s, text=t) for s, t in lines],
                hold=None if lines else 3.0)


@pytest.fixture
def proj(make_story):
    p = make_story(style="ink wash")
    p.write_cast_if_absent("narrator", CastEntry(kind="voice", name="Narrator"))
    p.write_cast_if_absent("tom", CastEntry(kind="character", name="Old Tom", description="a grey sailor"))
    p.write_cast_if_absent("fort", CastEntry(kind="place", name="The Fort", description="stone walls"))
    p.write_cast_if_absent("ann", CastEntry(kind="character", name="Ann"))
    return p


@pytest.fixture
def bd():
    return board(
        image_beat("b001", ["fort", "tom"], [("narrator", "The fortress rose."), ("tom", "We stay.")]),
        image_beat("b002", ["tom", "ann"], [("ann", "Yes.")]),
    )


def test_needed_cast_order(proj, bd):
    p = proj
    sheets, voices = needed_cast(bd, p.cast())
    assert sheets == ["fort", "tom", "ann"]
    assert voices == ["narrator", "tom", "ann"]


def test_needed_cast_no_narrator_when_silent(proj):
    b = board(image_beat("b001", ["tom"], [("tom", "Hi.")]), image_beat("b002", ["fort"]))
    sheets, voices = needed_cast(b, proj.cast())
    assert sheets == ["tom", "fort"] and voices == ["tom"]


def test_readiness_messages(proj):
    assert sheet_ready(proj, "tom") == "no approved sheet — run acs story cast tom"
    assert voice_ready(proj, "tom") == "no voice — run acs story cast tom"
    vdir = proj.voice_dir("tom")
    save_voice_at(vdir, VoiceSpec(description="x"))
    assert voice_ready(proj, "tom") == "voice not approved — run acs story approve voice tom <audition>"
    save_voice_at(vdir, VoiceSpec(source="clone"))
    assert "ref_text" in voice_ready(proj, "tom") and "acs story cast tom" in voice_ready(proj, "tom")
    save_voice_at(vdir, VoiceSpec(source="clone", ref_text="hi"))
    assert voice_ready(proj, "tom") is None
    save_voice_at(vdir, VoiceSpec(description="x", approved="a001"))
    assert voice_ready(proj, "tom") is None
    proj.set_cast_sheet("tom", "s001")
    assert sheet_ready(proj, "tom") is not None  # no sheet.png yet
    png(proj.sheet_path("tom"))
    assert sheet_ready(proj, "tom") is None


def test_cast_problems_flags(proj, bd):
    both = cast_problems(proj, bd, sheets=True, voices=True)
    assert len(both) == 6 and both[0].startswith("fort: ")
    assert len(cast_problems(proj, bd, sheets=True, voices=False)) == 3
    only_v = cast_problems(proj, bd, sheets=False, voices=True)
    assert [m.split(":")[0] for m in only_v] == ["narrator", "tom", "ann"]
    assert cast_problems(proj, bd, sheets=False, voices=False) == []


def test_sheet_prompt(proj):
    story, cast = proj.story, proj.cast()
    c = sheet_prompt(story, cast["tom"], False)
    assert c == ("ink wash. Character reference sheet of Old Tom: a grey sailor. Full-body front view and "
                 "three-quarter view side by side, plus a head-and-shoulders close-up, on a plain light-grey "
                 "background, even lighting, no text, no labels.")
    assert sheet_prompt(story, cast["tom"], True).endswith(" Match the person in the reference images.")
    assert sheet_prompt(story, cast["fort"], True) == "ink wash. Establishing view of The Fort: stone walls. No people, no text."


def test_make_sheets_sizes_and_records(proj):
    backend = FakeBackend()
    takes = make_sheets(proj, backend, "tom", count=2, seed=5)
    assert [t.take_id for t in takes] == ["s001", "s002"]
    assert [t.seed for t in takes] == [5, 6]
    assert (takes[0].width, takes[0].height) == proj.story.sheet_size()
    assert (proj.cast_dir("tom") / "sheets" / "s001.png").is_file()
    assert (proj.cast_dir("tom") / "sheets" / "s001.yaml").is_file()
    more = make_sheets(proj, backend, "tom", count=1)
    assert more[0].take_id == "s003"
    place = make_sheets(proj, backend, "fort", count=1)[0]
    assert (place.width, place.height) == proj.story.draw_size()


def test_make_sheets_portrait_aspect(make_story):
    p = make_story(aspect="9:16")
    p.write_cast_if_absent("tom", CastEntry(kind="character", name="Tom"))
    p.write_cast_if_absent("fort", CastEntry(kind="place", name="Fort"))
    ch = make_sheets(p, FakeBackend(), "tom", count=1)[0]
    pl = make_sheets(p, FakeBackend(), "fort", count=1)[0]
    assert ch.width > ch.height and pl.height > pl.width


def test_user_refs_and_passed(proj):
    refs = proj.cast_dir("tom") / "refs"
    for n in ("d.png", "a.png", "c.jpg", "b.png"):
        png(refs / n)
    (refs / "notes.txt").write_text("x")
    assert [r.name for r in user_refs(proj, "tom")] == ["a.png", "b.png", "c.jpg"]
    backend = FakeBackend()
    t = make_sheets(proj, backend, "tom", count=1)[0]
    assert len(backend.calls[0].refs) == 3
    assert "Match the person" in backend.calls[0].prompt
    assert len(t.refs) == 3


def test_make_sheets_backend_error_keeps_earlier(proj):
    backend = FakeBackend(fail_stems={"s002"})
    with pytest.raises(BackendError):
        make_sheets(proj, backend, "tom", count=3)
    recs = proj.records(proj.cast_dir("tom") / "sheets", SheetTake)
    assert [r.take_id for r in recs] == ["s001"]


def test_approve_sheet(proj):
    make_sheets(proj, FakeBackend(), "tom", count=1)
    with pytest.raises(StoryError):
        approve_sheet(proj, "tom", "s009")
    approve_sheet(proj, "tom", "s001")
    assert proj.sheet_path("tom").is_file()
    assert proj.cast()["tom"].sheet == "s001"
    assert Image.open(proj.sheet_path("tom")).size == proj.story.sheet_size()
    assert sheet_ready(proj, "tom") is None


def test_speaker_lines(bd):
    assert speaker_lines(bd) == {"narrator": ["The fortress rose."], "tom": ["We stay."], "ann": ["Yes."]}


def test_draft_never_overwrites(proj, bd):
    proj.save_storyboard(bd)
    save_voice_at(proj.voice_dir("tom"), VoiceSpec(description="mine"))
    written = draft_voice_specs(proj, FakeVoiceDrafter(), ["narrator", "tom", "ann"])
    assert written == ["narrator", "ann"]
    assert load_voice_at(proj.voice_dir("tom")).description == "mine"
    assert load_voice_at(proj.voice_dir("narrator")).description


def test_draft_narrator_character(proj):
    proj.write_cast_if_absent("x", CastEntry(kind="character", name="X"))
    seen = {}

    class D:
        def draft(self, characters, lines):
            seen.update(characters)
            return {}

    proj.save_storyboard(board(image_beat("b001", ["tom"], [("narrator", "Hello there.")])))
    draft_voice_specs(proj, D(), ["narrator"])
    c = seen["narrator"]
    assert c.name == "Narrator" and c.tokens == "narrator"
    assert c.description == 'The narrator of "Test Story" (ink wash); a clear, warm, engaging storyteller.'


def test_audition_voice_line_and_hints(proj):
    long = " ".join(f"w{i}" for i in range(40))
    proj.save_storyboard(board(image_beat("b001", ["tom"], [("tom", long)])))
    save_voice_at(proj.voice_dir("tom"), VoiceSpec(description="gruff old man"))
    vb = FakeVoiceBackend()
    recs = audition_voice(proj, vb, "tom", count=2)
    assert len(recs) == 2
    assert recs[0].text == " ".join(f"w{i}" for i in range(25))
    save_voice_at(proj.voice_dir("ann"), VoiceSpec(description="soft"))
    r = audition_voice(proj, vb, "ann", count=1)[0]
    assert r.text == "This is how I sound when I tell the story."
    with pytest.raises(ValueError, match="acs story cast"):
        audition_voice(proj, vb, "narrator", count=1)


def test_hints():
    assert STORY_HINTS.approve == "acs story approve voice"


def test_blank_descriptions(proj):
    proj.write_cast_if_absent("yard", CastEntry(kind="place", name="Yard", description="  "))
    assert blank_descriptions(proj.cast()) == ["ann", "yard"]


def test_cast_problems_unknown_cast_id(proj):
    b = board(image_beat("b001", ["tom", "ghost"]), image_beat("b002", ["ghost", "narrator"]))
    probs = cast_problems(proj, b, sheets=True, voices=False)
    assert "b001: unknown cast id 'ghost'" in probs and "b002: unknown cast id 'ghost'" in probs
    assert not any("narrator" in m for m in probs)
    assert not any("unknown" in m for m in cast_problems(proj, b, sheets=False, voices=True))
