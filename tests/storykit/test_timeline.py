import pytest

from storykit.models import Beat, Card, Line, LineTake, Storyboard, ImageTake, TimingConfig
from storykit.project import StoryError
from storykit.timeline import beat_length, build_timeline, reading_time, voiced_length

T = TimingConfig()


def img(lines=0, hold=None):
    return Beat(id="b001", kind="image", picture="p",
                lines=[Line(speaker="n", text="x") for _ in range(lines)], hold=hold)


def card(type_, lines=0, **kw):
    kw.setdefault("title" if type_ != "term" else "heading", "T")
    return Beat(id="b001", kind="card", card=Card(type=type_, **kw),
                lines=[Line(speaker="n", text="x") for _ in range(lines)])


def test_voiced_length():
    assert voiced_length([2.0, 1.5], T) == pytest.approx(4.65)
    assert voiced_length([2.0], T) == pytest.approx(2.8)


def test_image_lines_and_floor_and_hold():
    assert beat_length(img(2), [2.0, 1.5], T) == pytest.approx(4.65)
    assert beat_length(img(1), [0.5], T) == 2.5
    assert beat_length(img(hold=6.0), [], T) == 6.0


def test_title_and_chapter():
    assert beat_length(card("title"), [], T) == 3.5
    assert beat_length(card("chapter", lines=0), [], T) == 2.5
    assert beat_length(card("chapter", lines=1), [4.0], T) == pytest.approx(4.8)
    assert beat_length(card("chapter", lines=1), [0.5], T) == 2.5


def test_reading_time():
    assert reading_time(Card(type="term", heading="A", body="b c")) == 3.0
    body = " ".join(["w"] * 30)
    assert reading_time(Card(type="term", heading="A", body=body)) == pytest.approx(31 / 3 + 1.5)


def test_term_lengths():
    c = card("term", heading="A", body=" ".join(["w"] * 30))
    rt = 31 / 3 + 1.5
    assert beat_length(c, [], T) == pytest.approx(rt)
    assert beat_length(card("term", lines=1, heading="A"), [5.0], T) == pytest.approx(5.8)
    assert beat_length(c.model_copy(update={"lines": [Line(speaker="n", text="x")]}), [1.0], T) == pytest.approx(rt)


def _line_take(p, bid, n, tid="t001", duration=2.0, outcome="ok", file="a.wav"):
    d = p.line_dir(bid, n)
    d.mkdir(parents=True, exist_ok=True)
    p.write_record(d, LineTake(take_id=tid, beat=bid, line=n, outcome=outcome, file=file, text_sent="x", seed=1,
                               engine="e", duration=duration, inputs_hash="h", created="now"), tid)


def _image_take(p, bid, tid="i001", outcome="ok", file="i.png"):
    d = p.beat_images_dir(bid)
    d.mkdir(parents=True, exist_ok=True)
    p.write_record(d, ImageTake(take_id=tid, beat=bid, outcome=outcome, file=file, prompt="p", negative="n",
                                seed=1, template="t", width=1, height=1, inputs_hash="h", created="now"), tid)


def _board(p, beats):
    p.save_storyboard(Storyboard(script_hash="h", beats=beats))


def picked(bid, texts, image="i001", take="t001", **kw):
    return Beat(id=bid, kind="image", picture="p", image=image,
                lines=[Line(speaker="n", text=t, take=take) for t in texts], **kw)


def test_no_storyboard(make_story):
    with pytest.raises(StoryError, match="no storyboard — run acs story board"):
        build_timeline(make_story())


def test_build_timeline(make_story):
    p = make_story()
    _board(p, [picked("b001", ["a", "b"]), Beat(id="b002", kind="card", card=Card(type="title", title="T"))])
    _line_take(p, "b001", 1, duration=2.0)
    _line_take(p, "b001", 2, duration=1.5, file="b.wav")
    _image_take(p, "b001")
    tl = build_timeline(p)
    b1, b2 = tl.beats
    assert b1.start == 0 and b1.end == pytest.approx(4.65) and b1.duration == pytest.approx(4.65)
    assert [l.n for l in b1.lines] == [1, 2]
    assert b1.lines[0].start == pytest.approx(0.3)
    assert b1.lines[1].start == pytest.approx(0.3 + 2.0 + 0.35)
    assert b1.lines[0].file == p.line_dir("b001", 1) / "a.wav"
    assert b1.image == p.beat_images_dir("b001") / "i.png"
    assert b2.start == b1.end and b2.end == pytest.approx(4.65 + 3.5) and b2.image is None
    assert tl.total == pytest.approx(8.15)


def test_missing_listed_together(make_story):
    p = make_story()
    _board(p, [picked("b004", ["a", "b"]), picked("b007", [], image=None, hold=2.0)])
    _line_take(p, "b004", 1)
    _line_take(p, "b004", 2, outcome="failed")
    with pytest.raises(StoryError) as e:
        build_timeline(p)
    assert str(e.value) == "b004 line 2: no picked take; b004: no picked image; b007: no picked image"


def test_allow_missing_estimates(make_story):
    p = make_story()
    _board(p, [picked("b001", ["one two three four five"], take=None, image=None)])
    tl = build_timeline(p, allow_missing=True)
    b = tl.beats[0]
    assert b.image is None and b.lines[0].file is None
    assert b.lines[0].duration == pytest.approx(2.0)
    assert b.duration == pytest.approx(0.3 + 2.0 + 0.5)
