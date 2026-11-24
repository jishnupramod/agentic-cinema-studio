import pytest
import yaml
from pydantic import ValidationError

from storykit.models import (
    Beat, Card, CastEntry, ImageProblem, ImageTake, Line, LineTake, SheetTake, Story, Storyboard,
)


def test_defaults_round_trip_yaml():
    s = Story(title="T")
    back = Story.model_validate(yaml.safe_load(yaml.safe_dump(s.model_dump(mode="json"))))
    assert back == s
    assert s.images.template == "qwen_edit_2511_lightning_2x"
    assert s.timing.min_beat_s == 2.5 and s.cards.accent == "#C9A227"
    assert s.brain.model == "sonnet" and s.voice.engine == "qwen3"


def test_unknown_key_rejected():
    with pytest.raises(ValidationError):
        Story(title="T", bogus=1)
    with pytest.raises(ValidationError):
        Story.model_validate({"title": "T", "images": {"nope": 1}})


def test_sizes():
    a = Story(title="T")
    assert a.output_size() == (1920, 1080) and a.draw_size() == (1024, 576) and a.sheet_size() == (1024, 576)
    b = Story(title="T", aspect="9:16")
    assert b.output_size() == (1080, 1920) and b.draw_size() == (576, 1024) and b.sheet_size() == (1024, 576)


def test_captions_mode():
    assert Story(title="T").captions_mode() == "srt"
    assert Story(title="T", aspect="9:16").captions_mode() == "both"
    assert Story(title="T", captions="burn").captions_mode() == "burn"


def test_voice_language():
    assert Story(title="T", language="fr").voice_language() == "fr"
    assert Story.model_validate({"title": "T", "language": "fr", "voice": {"language": "de"}}).voice_language() == "de"


def test_card_colour_validation():
    with pytest.raises(ValidationError):
        Story.model_validate({"title": "T", "cards": {"ink": "red"}})


def test_card_validation():
    with pytest.raises(ValidationError):
        Card(type="title")
    with pytest.raises(ValidationError):
        Card(type="chapter")
    with pytest.raises(ValidationError):
        Card(type="term", title="x")
    assert Card(type="term", heading="H").heading == "H"
    assert Card(type="title", title="T").title == "T"


def _img(**kw):
    base = dict(id="b001", kind="image", picture="a hill")
    base.update(kw)
    return Beat(**base)


def test_image_beat_valid():
    assert _img(lines=[Line(speaker="n", text="hi")]).hold is None
    assert _img(hold=3).hold == 3


def test_image_beat_rules():
    with pytest.raises(ValidationError):
        _img(card=Card(type="title", title="T"))
    with pytest.raises(ValidationError):
        _img(picture="  ", hold=2)
    with pytest.raises(ValidationError):
        _img(cast=["a", "b", "c", "d"], hold=2)
    with pytest.raises(ValidationError):
        _img()  # no lines, no hold
    with pytest.raises(ValidationError):
        _img(lines=[Line(speaker="n", text="hi")], hold=2)
    with pytest.raises(ValidationError):
        _img(hold=0)


def test_card_beat_rules():
    ok = Beat(id="b002", kind="card", card=Card(type="chapter", title="C"), hold=None)
    assert ok.card.title == "C"
    c = Card(type="chapter", title="C")
    with pytest.raises(ValidationError):
        Beat(id="b002", kind="card")
    with pytest.raises(ValidationError):
        Beat(id="b002", kind="card", card=c, cast=["a"])
    with pytest.raises(ValidationError):
        Beat(id="b002", kind="card", card=c, image="i001")
    with pytest.raises(ValidationError):
        Beat(id="b002", kind="card", card=c, overlay="x")
    with pytest.raises(ValidationError):
        Beat(id="b002", kind="card", card=c, hold=2)
    with pytest.raises(ValidationError):
        Beat(id="b002", kind="card", card=Card(type="title", title="T"), lines=[Line(speaker="n", text="x")])


def test_beat_id_pattern():
    with pytest.raises(ValidationError):
        _img(id="x1", hold=2)


def test_storyboard_duplicate_ids():
    b = _img(hold=2)
    with pytest.raises(ValidationError):
        Storyboard(script_hash="h", beats=[b, b])
    assert len(Storyboard(script_hash="h", beats=[b, _img(id="b002", hold=2)]).beats) == 2


def test_take_id_patterns():
    with pytest.raises(ValidationError):
        Line(speaker="n", text="x", take="x1")
    with pytest.raises(ValidationError):
        CastEntry(kind="place", name="n", sheet="k001")
    assert CastEntry(kind="place", name="n", sheet="s001").sheet == "s001"
    common = dict(beat="b001", prompt="p", negative="n", seed=1, template="t", width=1, height=1,
                  inputs_hash="h", created="c")
    with pytest.raises(ValidationError):
        ImageTake(take_id="t001", **common)
    t = ImageTake(take_id="i001", problems=[ImageProblem(severity="blocker", what="a"),
                                            ImageProblem(severity="minor", what="b"),
                                            ImageProblem(severity="minor", what="c")], **common)
    assert (t.blockers, t.minors) == (1, 2)
    with pytest.raises(ValidationError):
        LineTake(take_id="i001", beat="b001", line=1, text_sent="x", seed=None, engine="e",
                 inputs_hash="h", created="c")
    with pytest.raises(ValidationError):
        LineTake(take_id="t001", beat="b001", line=0, text_sent="x", seed=None, engine="e",
                 inputs_hash="h", created="c")
    with pytest.raises(ValidationError):
        SheetTake(take_id="x", cast_id="c", file="f", prompt="p", seed=1, template="t", width=1, height=1,
                  created="c")


def test_music_config_defaults_and_bounds():
    from storykit.models import MusicConfig
    m = Story(title="T").music
    assert m == MusicConfig()
    assert (m.enabled, m.template, m.candidates) == (True, "ace_step_15_turbo", 2)
    assert (m.bed_lufs, m.duck_db, m.margin_s, m.max_gen_s) == (-24.0, 12.0, 15.0, 600.0)
    assert (m.gap_s, m.silence_db, m.max_vocal_words, m.min_gen_s) == (3.0, -45.0, 3, 30.0)
    for bad in ({"candidates": 0}, {"candidates": 7}, {"bed_lufs": -9}, {"bed_lufs": -41},
                {"duck_db": -1}, {"duck_db": 31}, {"margin_s": -1}, {"max_gen_s": 30},
                {"gap_s": 0}, {"min_gen_s": 0.5}, {"nope": 1}):
        with pytest.raises(ValidationError):
            MusicConfig(**bad)
