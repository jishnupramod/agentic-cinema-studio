# tests/storykit/test_publish_text.py
from storykit.models import Beat, Card, Line
from storykit.publish.model import PublishPlan, ThumbPick
from storykit.publish.text import (Chapters, assemble_description, chapters, fmt_time, kit_markdown, parse_sources)
from storykit.timeline import PlacedBeat, Timeline


def card(bid, kind, title, lines=()):
    return Beat(id=bid, kind="card", units=["u001"], card=Card(type=kind, title=title),
                lines=[Line(speaker="narrator", text=t) for t in lines])


def image(bid):
    return Beat(id=bid, kind="image", units=["u001"], picture="p", lines=[Line(speaker="narrator", text="x")])


def timeline(*spans, total):
    return Timeline(beats=[PlacedBeat(beat=b, start=s, end=e, lines=[], image=None) for b, s, e in spans], total=total)


def test_fmt_time():
    assert [fmt_time(s) for s in (0, 9.99, 61.2, 3599.9, 3600, 3725.4)] == \
        ["0:00", "0:09", "1:01", "59:59", "1:00:00", "1:02:05"]


def test_chapter_times_follow_the_timeline():
    tl = timeline((card("b001", "title", "The Fall"), 0, 3.5), (image("b002"), 3.5, 20.0),
                  (card("b003", "chapter", "One", lines=["A voiced chapter card."]), 20.0, 34.7),
                  (image("b004"), 34.7, 61.0), (card("b005", "chapter", "Two"), 61.0, 63.5),
                  (image("b006"), 63.5, 90.0), total=90.0)
    assert chapters(tl) == Chapters(["0:00 Intro", "0:20 One", "1:01 Two"], None)


def test_a_chapter_card_at_the_start_replaces_intro():
    tl = timeline((card("b001", "chapter", "One"), 0, 30), (card("b002", "chapter", "Two"), 30, 60),
                  (card("b003", "chapter", "Three"), 60, 90), total=90)
    assert chapters(tl).lines == ["0:00 One", "0:30 Two", "1:00 Three"]


def test_youtube_chapter_rules():
    few = timeline((card("b001", "title", "T"), 0, 3), (card("b002", "chapter", "One"), 3, 60), total=60)
    got = chapters(few)
    assert got.lines == [] and "at least 3" in got.why_not
    short = timeline((card("b001", "title", "T"), 0, 12), (card("b002", "chapter", "One"), 12, 18),
                     (card("b003", "chapter", "Two"), 18, 40), (card("b004", "chapter", "Three"), 40, 60), total=60)
    got = chapters(short)
    assert got.lines == [] and "One" in got.why_not and "10 seconds" in got.why_not
    last_short = timeline((card("b001", "title", "T"), 0, 20), (card("b002", "chapter", "One"), 20, 40),
                          (card("b003", "chapter", "Two"), 40, 45), total=45)
    assert "Two" in chapters(last_short).why_not


def test_a_short_intro_folds_into_the_first_chapter():
    tl = timeline((card("b001", "title", "T"), 0, 4), (card("b002", "chapter", "One"), 4.2, 30),
                  (card("b003", "chapter", "Two"), 30, 60), (card("b004", "chapter", "Three"), 60, 90), total=90)
    assert chapters(tl) == Chapters(["0:00 One", "0:30 Two", "1:00 Three"], None)
    two = timeline((card("b001", "title", "T"), 0, 4), (card("b002", "chapter", "One"), 4, 30),
                   (card("b003", "chapter", "Two"), 30, 60), total=60)
    got = chapters(two)                                   # folded, then too few: the intro isn't counted
    assert got.lines == [] and got.why_not.endswith("this story has 2")


def test_parse_sources(tmp_path):
    path = tmp_path / "sources.md"
    path.write_text("# Sources — T\n\n## One\n\n- A claim — [Britannica](https://britannica.com/x)\n"
                    "- Another — [Britannica](https://britannica.com/x)\n\n## Two\n\n"
                    "- Third — [NASA](https://nasa.gov/a)\n- broken line\n")
    assert parse_sources(path) == [("Britannica", "https://britannica.com/x"), ("NASA", "https://nasa.gov/a")]
    assert parse_sources(tmp_path / "missing.md") == []


def test_parse_sources_keeps_urls_with_parentheses(tmp_path):
    path = tmp_path / "sources.md"
    path.write_text("## One\n\n- Closest planet — [Mercury](https://en.wikipedia.org/wiki/Mercury_(planet))\n"
                    "- Odd — [Bad](https://x.org/a(b)\n")
    assert parse_sources(path) == [("Mercury", "https://en.wikipedia.org/wiki/Mercury_(planet)")]


def plan(**kw):
    base = dict(title="T", description="Hook first.\n\nSummary.", credits="Made with AI tools.",
                hashtags=["ColdWar", "History"], thumbnails=[ThumbPick(beat="b002", hook="Two words")])
    base.update(kw)
    return PublishPlan(**base)


def test_assemble_description_order_and_omissions():
    text = assemble_description(plan(), Chapters(["0:00 Intro", "0:20 One", "1:01 Two"], None),
                                [("NASA", "https://nasa.gov/a")])
    assert text == ("Hook first.\n\nSummary.\n\nChapters\n0:00 Intro\n0:20 One\n1:01 Two\n\nSources\n"
                    "NASA — https://nasa.gov/a\n\nMade with AI tools.\n\n#ColdWar #History\n")
    bare = assemble_description(plan(credits=" ", hashtags=[]), Chapters([], "too few"), [])
    assert bare == "Hook first.\n\nSummary.\n"


def test_kit_markdown_has_everything():
    md = kit_markdown(plan(alternates=["Alt one"], tags=["a", "b"]), "DESC", ["chapters left out: too few"],
                      ["thumbnail-1.jpg", "cover-1.jpg"])
    for part in ("# T", "Alt one", "DESC", "a, b", "thumbnail-1.jpg", "cover-1.jpg", "chapters left out",
                 "export/story.mp4", "altered or synthetic"):
        assert part in md
