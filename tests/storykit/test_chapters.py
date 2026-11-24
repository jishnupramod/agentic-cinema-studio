# tests/storykit/test_chapters.py
from storykit.board import assemble, chunk_units, draft_from_json
from storykit.brain.boarder import FakeBoarder
from storykit.chapters import (Fingerprint, beats_fingerprint, beats_title, board_chapters, music_cues,
                               pair_chapters, split_units, units_chapter, units_fingerprint, units_title)
from storykit.models import Story
from storykit.music.plan import cue_spans
from storykit.script import parse_script, script_hash
from storykit.timeline import PlacedBeat, Timeline

SCRIPT = """# The Fall
_A short history_

Before it all began. It was quiet.

## One

[1453 — Constantinople]

The fortress rose. It cut the strait.

> **Rumeli Hisarı**
> A castle on the Bosphorus.

## Two

The river ran red.

MEHMED: The city is mine.

The siege ended.
"""


def board_of(text: str, pace: str = "normal"):
    parsed = parse_script(text, {})
    story = Story(title="The Fall", pace=pace)
    fake = FakeBoarder()
    drafts = [draft_from_json(fake.draft(c, {}, story, None)) for c in chunk_units(parsed)]
    return parsed, assemble(parsed, drafts, script_hash(text))


def test_fingerprints_of_units_and_of_their_beats_agree():
    parsed, board = board_of(SCRIPT)
    chunks, groups = split_units(parsed.units), board_chapters(board)
    assert len(chunks) == len(groups) == 3                 # the opening (title + first lines), One, Two
    for chunk, group in zip(chunks, groups):
        assert units_fingerprint(chunk) == beats_fingerprint(group)
    assert [units_title(c) for c in chunks] == ["The Fall", "One", "Two"]
    assert [beats_title(g) for g in groups] == ["The Fall", "One", "Two"]
    assert [units_chapter(c) for c in chunks] == ["", "One", "Two"]


def test_music_cues_follow_cue_spans():
    """Each chapter that starts a cue gets the cue `cue_spans` numbers for it — with an opening, without one (the
    script starts with a heading), and without headings."""
    heading_first = "## One" + SCRIPT.split("## One", 1)[1]
    for text in (SCRIPT, heading_first, "# Tiny\n\nThe fortress rose.\n\n[1453]\n\nThe river ran red.\n"):
        parsed, board = board_of(text)
        chunks, groups = split_units(parsed.units), board_chapters(board)
        timeline = Timeline([PlacedBeat(b, float(i), float(i + 1), [], None) for i, b in enumerate(board.beats)],
                            float(len(board.beats)))
        cues = music_cues([g[0].card is not None and g[0].card.type == "chapter" for g in groups])
        assert cues == music_cues([c[0].kind == "chapter" for c in chunks])
        assert [(c, units_chapter(u)) for c, u in zip(cues, chunks) if c is not None] == \
            [(s.id, s.chapter) for s in cue_spans(timeline)]
    assert music_cues([False, True, True]) == [None, "c01", "c02"]
    assert music_cues([True, True]) == ["c01", "c02"]
    assert music_cues([False]) == ["c01"]


def test_a_new_first_chapter_leaves_the_opening_and_the_rest_intact():
    moved = SCRIPT.replace("## One", "## Zero\n\nFirst things first.\n\n## One")
    a = [units_fingerprint(c) for c in split_units(parse_script(SCRIPT, {}).units)]
    b = [units_fingerprint(c) for c in split_units(parse_script(moved, {}).units)]
    assert a[0] == b[0] and a[1:] == b[2:]


def test_fingerprint_ignores_grouping_and_whitespace():
    _, normal = board_of(SCRIPT)
    _, dense = board_of(SCRIPT.replace("The fortress rose. It cut the strait.",
                                       "The fortress   rose.\nIt cut the strait."), pace="dense")
    assert [beats_fingerprint(g) for g in board_chapters(normal)] == \
        [beats_fingerprint(g) for g in board_chapters(dense)]


def test_fingerprint_sees_wording_overlays_and_cards():
    parsed, _ = board_of(SCRIPT)
    base = [units_fingerprint(c) for c in chunk_units(parsed)]
    for old, new in (("The river ran red.", "The river ran crimson."),
                     ("[1453 — Constantinople]", "[1453 — Istanbul]"),
                     ("A castle on the Bosphorus.", "A fortress on the Bosphorus."),
                     ("MEHMED: The city", "MURAD: The city")):
        p, _ = board_of(SCRIPT.replace(old, new))
        assert [units_fingerprint(c) for c in chunk_units(p)] != base, old


def test_no_chapters_is_one_chunk_titled_by_the_story():
    parsed, board = board_of("# Tiny\n\nOne sentence. Two sentences.\n")
    assert len(board_chapters(board)) == len(split_units(parsed.units)) == 1
    assert units_title(split_units(parsed.units)[0]) == "Tiny" and units_chapter(split_units(parsed.units)[0]) == ""


def fp(*texts: str) -> Fingerprint:
    return Fingerprint(tuple(("speech", "narrator", t) for t in texts), ())


def test_pairing_reorder_and_duplicates():
    a, b, c = fp("a"), fp("b"), fp("c")
    p = pair_chapters([b, a, a], ["B", "A", "A"], [a, b, a], ["A", "B", "A"])
    assert [(x.new, x.old, x.how) for x in p.pairs] == [(0, 1, "reused"), (1, 0, "reused"), (2, 2, "reused")]
    assert p.removed == []
    p = pair_chapters([a, c], ["A", "C"], [a, b], ["A", "B"])
    assert [(x.old, x.how) for x in p.pairs] == [(0, "reused"), (1, "paired")]       # by position


def test_pairing_by_title_then_position_new_and_removed():
    a, a2, b2, c = fp("a"), fp("a changed"), fp("b changed"), fp("c")
    p = pair_chapters([c, b2, a2], ["C", "B", "A"], [a, fp("b")], ["A", "B"])
    assert [(x.old, x.how) for x in p.pairs] == [(None, "new"), (1, "paired"), (0, "paired")]
    p = pair_chapters([a], ["A"], [a, fp("b")], ["A", "B"])
    assert p.removed == [1]
