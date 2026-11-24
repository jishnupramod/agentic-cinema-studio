import hashlib
from pathlib import Path

import pytest
from PIL import Image

from storykit.models import Beat, Card, CardTheme, Line
from storykit.render.captions import LIMITS, Cue, draw_caption, split_cues, timeline_cues, to_srt
from storykit.timeline import PlacedBeat, PlacedLine, Timeline
from .conftest import assert_golden

THEME = CardTheme()
TEXT = "In 1452, a twenty-year-old sultan began building a fortress on the Bosphorus."
GOLDEN = {
    ('cap', '16:9'): 'f34afecc104dbf4fc71129677f4b59120ec2c26591e7db90b64ccec56b13a212',
    ('cap', '9:16'): '326a6450b9829b1a2004033141a2f05f1287b6eed914d946ff82f6c6a62857a6',
}


def test_split_cues_limits_and_timing():
    cues = split_cues(TEXT, 10.0, 6.0, 42, 2)
    assert cues[0].start == 10.0 and cues[-1].end == pytest.approx(16.0)
    for a, b in zip(cues, cues[1:]):
        assert a.end == pytest.approx(b.start)
    for c in cues:
        rows = c.text.split("\n")
        assert len(rows) <= 2 and all(len(r) <= 42 for r in rows)
    assert " ".join(c.text.replace("\n", " ") for c in cues) == TEXT


def test_split_cues_portrait_three_rows():
    cues = split_cues(TEXT, 0.0, 5.0, 24, 3)
    assert all(len(c.text.split("\n")) <= 3 and all(len(r) <= 24 for r in c.text.split("\n")) for c in cues)


def test_split_cues_time_proportional_to_chars():
    cues = split_cues("aaaa bbbb cccc dddd", 0.0, 8.0, 9, 1)  # rows: "aaaa bbbb", "cccc dddd"
    assert [c.text for c in cues] == ["aaaa bbbb", "cccc dddd"]
    assert cues[0].end == pytest.approx(4.0)
    cues = split_cues("aa bbbbbb", 0.0, 8.0, 2, 1)  # rows "aa" and "bbbbbb" (long word own row)
    assert cues[0].end == pytest.approx(2.0)


def test_split_cues_long_word_and_empty():
    w = "x" * 60
    cues = split_cues(f"see {w} now", 0.0, 3.0, 24, 2)
    rows = [r for c in cues for r in c.text.split("\n")]
    assert w in rows
    assert split_cues("   ", 0.0, 3.0, 24, 2) == []


def test_to_srt():
    out = to_srt([Cue(1.25, 3.0, "hello\nworld"), Cue(3661.5, 3662.0, "late")])
    assert out == "1\n00:00:01,250 --> 00:00:03,000\nhello\nworld\n\n2\n01:01:01,500 --> 01:01:02,000\nlate\n\n"
    assert to_srt([]) == ""


def test_timeline_cues_skips_cards():
    line = lambda n, s: PlacedLine(n=n, start=s, duration=2.0, file=Path("x.wav"), text="Short line.")
    img = Beat(id="b001", kind="image", picture="p", lines=[Line(speaker="n", text="Short line.")])
    crd = Beat(id="b002", kind="card", card=Card(type="chapter", title="C"), lines=[Line(speaker="n", text="Chapter words.")])
    tl = Timeline(beats=[PlacedBeat(img, 0, 3, [line(1, 0.5)], Path("i.png")),
                         PlacedBeat(crd, 3, 6, [line(1, 3.5)], None)], total=6)
    cues = timeline_cues(tl, "16:9")
    assert [c.text for c in cues] == ["Short line."] and cues[0].start == 0.5 and cues[0].end == 2.5


@pytest.mark.parametrize("aspect,size,frac", [("16:9", (1920, 1080), 0.92), ("9:16", (1080, 1920), 0.78)])
def test_draw_caption_box_and_golden(aspect, size, frac):
    bg = (90, 100, 110)
    f = Image.new("RGB", size, bg)
    draw_caption(f, "In 1452, a twenty-year-old sultan\nbegan building a fortress.", THEME, aspect)
    changed = [(x, y) for y in range(0, size[1], 1) for x in range(size[0] // 4, 3 * size[0] // 4, 3) if f.getpixel((x, y)) != bg]
    bottom = max(y for _, y in changed)
    assert abs(bottom - frac * size[1]) <= 2
    assert max(y for _, y in changed) < size[1]
    key = ("cap", aspect)
    assert_golden(hashlib.sha256(f.tobytes()).hexdigest(), GOLDEN[key])


def test_limits():
    assert LIMITS == {"16:9": (42, 2), "9:16": (24, 3)}


def test_timeline_cues_include_cards_for_srt():
    line = lambda n, s, t: PlacedLine(n=n, start=s, duration=2.0, file=Path("x.wav"), text=t)
    img = Beat(id="b001", kind="image", picture="p", lines=[Line(speaker="n", text="Short line.")])
    term = Beat(id="b002", kind="card", card=Card(type="term", heading="Walls", body="Stone."),
                lines=[Line(speaker="n", text="Term words.")])
    tl = Timeline(beats=[PlacedBeat(img, 0, 3, [line(1, 0.5, "Short line.")], Path("i.png")),
                         PlacedBeat(term, 3, 6, [line(1, 3.5, "Term words.")], None)], total=6)
    assert [c.text for c in timeline_cues(tl, "16:9", include_cards=True)] == ["Short line.", "Term words."]
    assert [c.text for c in timeline_cues(tl, "16:9")] == ["Short line."]
