import pytest

from storykit.board import (
    BoardDraft,
    BoardProblem,
    CastStub,
    DraftBeat,
    assemble,
    chunk_units,
    draft_from_json,
    overlay_problems,
    run_board,
    speaker_stubs,
    validate_draft,
)
from storykit.brain.boarder import FakeBoarder
from storykit.models import CastEntry
from storykit.project import StoryError
from storykit.script import ScriptProblem, parse_script, script_hash

SCRIPT = """# The Fall
_A siege_

## Prologue

[1452 — Rumeli Hisarı]

The fortress rose in four months. It cut the strait.

> **Theodosian Walls**
> Three layers of stone.

OLD TOM: We will not yield. Not today!

## The Siege
Cannons roared.
"""
# u001 title, u002 chapter, u003 overlay, u004-5 narration, u006 term, u007-8 tom, u009 chapter, u010 narration

CAST = {"old_tom": CastEntry(kind="character", name="Old Tom"), "narrator": CastEntry(kind="voice", name="Narrator")}


def good_chunk1() -> BoardDraft:
    return BoardDraft(
        beats=[
            DraftBeat(["u001"], "card"),
            DraftBeat(["u002"], "card"),
            DraftBeat(["u004", "u005"], "image", "A fortress on a hill", [], "push_in"),
            DraftBeat(["u006"], "card"),
            DraftBeat(["u007", "u008"], "image", "An old man at a gate", ["old_tom"], "pan_left"),
        ],
        cast=[],
    )


def chunks():
    return chunk_units(parse_script(SCRIPT))


def problems(draft, chunk=None, cast=None, pace="normal"):
    return validate_draft(chunk or chunks()[0], draft, cast if cast is not None else CAST, pace)


# --- chunking / overlays / stubs -------------------------------------------------------

def test_chunk_units_by_chapter():
    c = chunks()
    assert [[u.id for u in ch] for ch in c] == [
        ["u001", "u002", "u003", "u004", "u005", "u006", "u007", "u008"], ["u009", "u010"]]


def test_chunk_units_without_chapters():
    p = parse_script("# T\n\nHello there. Again.\n")
    assert [[u.id for u in ch] for ch in chunk_units(p)] == [["u001", "u002", "u003"]]


def test_chunk_units_preface_before_first_chapter():
    p = parse_script("Hello there.\n\n## One\nBye now.\n")
    assert [[u.id for u in ch] for ch in chunk_units(p)] == [["u001", "u002", "u003"]]


def test_overlay_ok():
    assert overlay_problems(parse_script(SCRIPT)) == []


def test_overlay_before_chapter_at_end_and_doubled():
    p = parse_script("Hi there.\n\n[a]\n\n## Two\nMore.\n\n[b]\n[c]\nText.\n\n[end]\n")
    got = overlay_problems(p)
    assert [(n, "must be followed by narration" in m) for n, m in got] == [(3, True), (8, True), (12, True)]
    assert "[a]" in got[0][1]


def test_overlay_before_term_card():
    p = parse_script("Hi.\n\n[x]\n\n> **Term** body\n\nOk.\n")
    assert len(overlay_problems(p)) == 1


def test_speaker_stubs():
    p = parse_script(SCRIPT)
    stubs = speaker_stubs(p, {})
    assert [(s.id, s.kind, s.name) for s in stubs] == [("old_tom", "character", "Old Tom")]
    assert speaker_stubs(p, {"old_tom": CastEntry(kind="character", name="X")}) == []


# --- draft_from_json ---------------------------------------------------------------------

def test_draft_from_json_tolerant():
    d = draft_from_json({"beats": [{"units": ["u1"], "kind": "card"},
                                   {"units": ["u2"], "kind": "image", "picture": "p", "cast": ["a"], "move": "still"}],
                         "cast": [{"id": "a", "kind": "place", "name": "A"}]})
    assert d.beats[0] == DraftBeat(["u1"], "card", "", [], "push_in")
    assert d.beats[1].cast == ["a"] and d.beats[1].move == "still"
    assert d.cast == [CastStub("a", "place", "A", "")]
    assert draft_from_json({"beats": []}).cast == []


@pytest.mark.parametrize("raw", [
    {"beats": "x"}, {"beats": [1]}, {"beats": [{"units": "u1", "kind": "card"}]},
    {"beats": [{"units": ["u1"], "kind": "video"}]}, {"beats": [{"units": [1], "kind": "card"}]},
    {"beats": [], "cast": [{"kind": "place"}]}, {}, [],
])
def test_draft_from_json_wrong_types(raw):
    with pytest.raises(BoardProblem) as e:
        draft_from_json(raw)
    assert e.value.problems


# --- validate_draft ----------------------------------------------------------------------

def test_valid_draft_passes():
    assert problems(good_chunk1()) == []


def test_missing_unit():
    d = good_chunk1()
    d.beats[2].units = ["u004"]
    got = problems(d)
    assert any("u005" in m and "not placed" in m for m in got)


def test_duplicate_unit():
    d = good_chunk1()
    d.beats[4].units = ["u005", "u007", "u008"]
    got = problems(d)
    assert any("beat 4" in m and "u005" in m and "beat 2" in m for m in got)


def test_unknown_unit():
    d = good_chunk1()
    d.beats[4].units = ["u007", "u008", "u099"]
    assert any("beat 4" in m and "u099" in m and "unknown" in m for m in problems(d))


def test_overlay_id_listed():
    d = good_chunk1()
    d.beats[2].units = ["u003", "u004", "u005"]
    assert any("u003" in m and "overlay" in m for m in problems(d))


def test_out_of_order():
    d = good_chunk1()
    d.beats[2].units = ["u005", "u004"]
    assert any("beat 2" in m and "out of order" in m for m in problems(d))


def test_empty_beat():
    d = good_chunk1()
    d.beats.append(DraftBeat([], "image", "p"))
    assert any("beat 5" in m and "no units" in m for m in problems(d))


def test_card_unit_must_be_first():
    d = good_chunk1()
    d.beats[2:4] = [DraftBeat(["u004", "u005", "u006"], "card")]
    assert any("u006" in m and "first" in m for m in problems(d))


def test_card_unit_in_image_beat():
    d = good_chunk1()
    d.beats[3].kind = "image"
    d.beats[3].picture = "x"
    assert any("beat 3" in m and "u006" in m and "kind must be card" in m for m in problems(d))


def test_two_card_units_in_a_beat():
    d = good_chunk1()
    d.beats[0:2] = [DraftBeat(["u001", "u002"], "card")]
    assert any("beat 0" in m and "more than one card" in m for m in problems(d))


def test_card_beat_without_card_unit():
    d = good_chunk1()
    d.beats[2].kind = "card"
    assert any("beat 2" in m and "card beat must start with a card unit" in m for m in problems(d))


def test_title_beat_with_speech():
    d = BoardDraft(beats=[DraftBeat(["u001", "u004"], "card"), DraftBeat(["u002"], "card"),
                          DraftBeat(["u005"], "image", "p"), DraftBeat(["u006"], "card"),
                          DraftBeat(["u007", "u008"], "image", "p")], cast=[])
    assert any("beat 0" in m and "title" in m and "no speech" in m for m in problems(d))


def test_chapter_beat_with_three_speech():
    p = parse_script("## A\nOne here. Two here. Three here.\n")
    d = BoardDraft(beats=[DraftBeat(["u001", "u002", "u003", "u004"], "card")], cast=[])
    got = validate_draft(chunk_units(p)[0], d, CAST, "normal")
    assert any("beat 0" in m and "at most 2 speech" in m for m in got)


def test_image_beat_over_pace_words():
    p = parse_script("word " * 20 + "end. " + "More " * 20 + "end.\n")
    chunk = chunk_units(p)[0]
    two = BoardDraft(beats=[DraftBeat(["u001", "u002"], "image", "p")], cast=[])
    assert validate_draft(chunk, two, CAST, "dense") != []
    assert any("beat 0" in m and "18" in m for m in validate_draft(chunk, two, CAST, "dense"))
    assert validate_draft(chunk, two, CAST, "sparse") == []
    one = BoardDraft(beats=[DraftBeat(["u001"], "image", "p"), DraftBeat(["u002"], "image", "p")], cast=[])
    assert validate_draft(chunk, one, CAST, "dense") == []
    long1 = parse_script("word " * 60 + "end.\n")
    d1 = BoardDraft(beats=[DraftBeat(["u001"], "image", "p")], cast=[])
    assert validate_draft(chunk_units(long1)[0], d1, CAST, "dense") == []


def test_blank_picture():
    d = good_chunk1()
    d.beats[2].picture = "  "
    assert any("beat 2" in m and "picture" in m for m in problems(d))


def test_bad_move():
    d = good_chunk1()
    d.beats[2].move = "zoom"
    assert any("beat 2" in m and "move" in m and "zoom" in m for m in problems(d))


def test_too_many_cast():
    d = good_chunk1()
    d.beats[4].cast = ["old_tom", "a", "b", "c"]
    assert any("beat 4" in m and "at most 3" in m for m in problems(d))


def test_unknown_cast_and_voice_cast():
    d = good_chunk1()
    d.beats[2].cast = ["ghost", "narrator"]
    got = problems(d)
    assert any("beat 2" in m and "ghost" in m for m in got)
    assert any("beat 2" in m and "narrator" in m for m in got)


def test_cast_from_draft_stub_ok():
    d = good_chunk1()
    d.beats[2].cast = ["fortress"]
    d.cast = [CastStub("fortress", "place", "The Fortress")]
    assert problems(d) == []


def test_stub_rules():
    d = good_chunk1()
    d.cast = [CastStub("Bad-Id", "place", "x"), CastStub("narrator", "character", "N"),
              CastStub("old_tom", "place", "Tom's place")]
    got = problems(d)
    assert any("Bad-Id" in m for m in got)
    assert any("narrator" in m and "cast" in m for m in got)
    assert any("old_tom" in m and "already" in m for m in got)
    d.cast = [CastStub("old_tom", "character", "Old Tom")]
    assert problems(d) == []


def test_overlay_cannot_attach_to_card_beat():
    p = parse_script("## A\n\n[x]\n\nSpoken here.\n")
    d = BoardDraft(beats=[DraftBeat(["u001", "u003"], "card")], cast=[])
    assert any("overlay" in m and "beat 0" in m for m in validate_draft(chunk_units(p)[0], d, CAST, "normal"))


def test_two_overlays_in_one_beat():
    p = parse_script("[x]\n\nFirst here.\n\n[y]\n\nSecond here.\n")
    d = BoardDraft(beats=[DraftBeat(["u002", "u004"], "image", "p")], cast=[])
    assert any("more than one overlay" in m for m in validate_draft(chunk_units(p)[0], d, CAST, "normal"))


# --- assemble ----------------------------------------------------------------------------

def test_assemble():
    p = parse_script(SCRIPT)
    d1 = good_chunk1()
    d2 = BoardDraft(beats=[DraftBeat(["u009"], "card"), DraftBeat(["u010"], "image", "Cannons firing", [], "still")],
                    cast=[])
    board = assemble(p, [d1, d2], "HASH")
    assert board.script_hash == "HASH"
    assert [b.id for b in board.beats] == [f"b00{i}" for i in range(1, 8)]
    b = board.beats
    assert b[0].card.type == "title" and b[0].card.title == "The Fall" and b[0].card.subtitle == "A siege"
    assert b[1].card.type == "chapter" and b[1].card.title == "Prologue"
    assert b[2].overlay == "1452 — Rumeli Hisarı" and b[2].units == ["u003", "u004", "u005"]
    assert [(ln.speaker, ln.text) for ln in b[2].lines] == [("narrator", "The fortress rose in four months. It cut the strait.")]
    assert b[2].hold is None and b[2].picture == "A fortress on a hill" and b[2].move == "push_in"
    assert b[3].card.type == "term" and b[3].card.heading == "Theodosian Walls"
    assert b[3].card.body == "Three layers of stone."
    assert b[4].cast == ["old_tom"] and b[4].move == "pan_left"
    assert [(ln.speaker, ln.text) for ln in b[4].lines] == [("old_tom", "We will not yield. Not today!")]
    assert b[4].overlay is None
    assert b[6].move == "still" and b[6].units == ["u010"]


def test_assemble_lines_split_by_speaker():
    p = parse_script("Narration here.\n\nOLD TOM: Hello.\n\nMore narration.\n")
    d = BoardDraft(beats=[DraftBeat(["u001", "u002", "u003"], "image", "p")], cast=[])
    board = assemble(p, [d], "h")
    assert [(ln.speaker, ln.text) for ln in board.beats[0].lines] == [
        ("narrator", "Narration here."), ("old_tom", "Hello."), ("narrator", "More narration.")]


# --- run_board ---------------------------------------------------------------------------

class Scripted:
    name = "scripted"

    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    def draft(self, chunk, cast, story, problems):
        self.calls.append(([u.id for u in chunk], sorted(cast), story.pace, problems))
        return self.replies.pop(0)


def raw_of(d: BoardDraft) -> dict:
    return {"beats": [{"units": b.units, "kind": b.kind, "picture": b.picture, "cast": b.cast, "move": b.move}
                      for b in d.beats],
            "cast": [{"id": s.id, "kind": s.kind, "name": s.name, "description": s.description} for s in d.cast]}


CH2 = BoardDraft(beats=[DraftBeat(["u009"], "card"), DraftBeat(["u010"], "image", "Cannons", [], "still")], cast=[])
ONE_CHAPTER = "# T\n\nHello there. Second sentence.\n"


def test_run_board_retry_then_ok(make_story):
    p = make_story(script=SCRIPT)
    bad = good_chunk1()
    bad.beats[2].picture = ""
    good = good_chunk1()
    good.cast = [CastStub("fortress", "place", "The Fortress", "on a hill")]
    b = Scripted([raw_of(bad), raw_of(good), raw_of(CH2)])
    board = run_board(p, b)
    assert len(board.beats) == 7
    assert b.calls[0][3] is None
    assert b.calls[1][3] and "picture" in b.calls[1][3][0]
    assert b.calls[2][3] is None
    assert p.storyboard() == board and board.script_hash == script_hash(SCRIPT)
    cast = p.cast()
    assert cast["fortress"].kind == "place" and cast["fortress"].description == "on a hill"
    assert cast["old_tom"].kind == "character" and cast["narrator"] == CastEntry(kind="voice", name="Narrator")


def test_run_board_two_bad_replies(make_story):
    p = make_story(script=SCRIPT)
    bad = good_chunk1()
    bad.beats[2].picture = ""
    bad.cast = [CastStub("fortress", "place", "The Fortress")]
    b = Scripted([raw_of(bad), raw_of(bad)])
    with pytest.raises(BoardProblem) as e:
        run_board(p, b)
    assert e.value.problems
    assert p.storyboard() is None and "fortress" not in p.cast()


def test_run_board_wrong_types_retried(make_story):
    p = make_story(script=ONE_CHAPTER)
    b = Scripted([{"beats": "nope"}, {"beats": [{"units": ["u001"], "kind": "card"},
                                                {"units": ["u002", "u003"], "kind": "image", "picture": "p",
                                                 "cast": [], "move": "still"}], "cast": []}])
    assert len(run_board(p, b).beats) == 2
    assert b.calls[1][3]


def test_run_board_refuses_when_takes_exist(make_story):
    p = make_story(script=ONE_CHAPTER)
    (p.root / "beats" / "b002" / "images").mkdir(parents=True)
    (p.root / "beats" / "b002" / "images" / "i001.png").write_bytes(b"x")
    with pytest.raises(StoryError, match="board --force keeps them in beats.prev-"):
        run_board(p, FakeBoarder())
    assert p.storyboard() is None and p.cast() == {}


def test_run_board_storyboard_alone_is_not_takes(make_story):
    p = make_story(script=ONE_CHAPTER)
    run_board(p, FakeBoarder())
    run_board(p, FakeBoarder())


def test_run_board_force_moves_beats(make_story):
    p = make_story(script=ONE_CHAPTER)
    take = p.root / "beats" / "b002" / "lines" / "1" / "t001.wav"
    take.parent.mkdir(parents=True)
    take.write_bytes(b"x")
    run_board(p, FakeBoarder(), force=True)
    prevs = list(p.root.glob("beats.prev-*"))
    assert len(prevs) == 1 and (prevs[0] / "b002" / "lines" / "1" / "t001.wav").is_file()
    assert not (p.root / "beats").exists() or not any((p.root / "beats").rglob("t001.wav"))
    assert p.storyboard() is not None


def test_run_board_never_overwrites_cast(make_story):
    p = make_story(script=SCRIPT)
    p.write_cast_if_absent("old_tom", CastEntry(kind="character", name="Old Tom", description="mine"))
    p.write_cast_if_absent("fortress", CastEntry(kind="place", name="Fortress", description="mine"))
    good = good_chunk1()
    good.cast = [CastStub("fortress", "place", "New", "theirs")]
    run_board(p, Scripted([raw_of(good), raw_of(CH2)]))
    assert p.cast()["fortress"].description == "mine"
    assert p.cast()["old_tom"].description == "mine"


def test_run_board_no_narrator_without_narration(make_story):
    p = make_story(script="OLD TOM: Hello there.\n")
    run_board(p, FakeBoarder())
    assert "narrator" not in p.cast()


def test_run_board_uses_existing_cast_names(make_story):
    p = make_story(script="# T\n\nBOB: Hello there.\n")
    p.write_cast_if_absent("bobby", CastEntry(kind="character", name="Bob"))
    b = Scripted([{"beats": [{"units": ["u001"], "kind": "card", "picture": "", "cast": [], "move": "still"},
                             {"units": ["u002"], "kind": "image", "picture": "p", "cast": ["bobby"], "move": "still"}],
                   "cast": []}])
    board = run_board(p, b)
    assert board.beats[1].lines[0].speaker == "bobby"
    assert "bob" not in p.cast()


def test_run_board_pace_override_not_saved(make_story):
    p = make_story(script=ONE_CHAPTER)
    b = Scripted([{"beats": [{"units": ["u001"], "kind": "card", "picture": "", "cast": [], "move": "still"},
                             {"units": ["u002", "u003"], "kind": "image", "picture": "p", "cast": [], "move": "still"}],
                   "cast": []}])
    run_board(p, b, pace="dense")
    assert b.calls[0][2] == "dense" and p.story.pace == "normal"


def test_run_board_script_problems(make_story):
    p = make_story(script="Hi.\n\n[x]\n")
    with pytest.raises(ScriptProblem) as e:
        run_board(p, FakeBoarder())
    assert e.value.problems[0][0] == 3
    p2 = make_story("s2", script="# T\n### x\nHi.\n")
    with pytest.raises(ScriptProblem):
        run_board(p2, FakeBoarder())


def test_run_board_one_call_per_chapter(make_story):
    script = "## A\nOne here.\n\n## B\nTwo here.\n\n## C\nThree here.\n"
    p = make_story(script=script)
    calls = []

    class Counting(FakeBoarder):
        def draft(self, chunk, cast, story, problems):
            calls.append(chunk[0].id)
            return super().draft(chunk, cast, story, problems)

    board = run_board(p, Counting())
    assert calls == ["u001", "u003", "u005"] and len(board.beats) == 6


# --- FakeBoarder -------------------------------------------------------------------------

@pytest.mark.parametrize("pace", ["sparse", "normal", "dense"])
def test_fake_boarder_always_validates(make_story, pace):
    p = make_story(script=SCRIPT, pace=pace)
    board = run_board(p, FakeBoarder())
    assert len(board.beats) >= 5
    assert p.storyboard() == board


def test_fake_boarder_long_and_many_overlays(make_story):
    script = ("# T\n\n[a]\n\nOne here. Two here.\n\n[b]\n\nThree here. Four here.\n\n"
              + "Long " * 40 + "sentence. Tiny.\n")
    for pace in ("sparse", "normal", "dense"):
        p = make_story(f"s-{pace}", script=script, pace=pace)
        board = run_board(p, FakeBoarder())
        assert sum(1 for b in board.beats if b.overlay) == 2


# --- cross-chapter cast continuity -------------------------------------------------------

TWO_CH = "## A\nOne here.\n\n## B\nTwo here.\n"



def _two_chapter_replies(second_stub=None):
    first = {"beats": [{"units": ["u001"], "kind": "card", "picture": "", "cast": [], "move": "still"},
                       {"units": ["u002"], "kind": "image", "picture": "p", "cast": ["walls"], "move": "still"}],
             "cast": [{"id": "walls", "kind": "place", "name": "Walls", "description": "stone"}]}
    second = {"beats": [{"units": ["u003"], "kind": "card", "picture": "", "cast": [], "move": "still"},
                        {"units": ["u004"], "kind": "image", "picture": "p", "cast": ["walls"], "move": "still"}],
              "cast": [second_stub] if second_stub else []}
    return first, second


def test_pending_stubs_visible_to_later_chapters(make_story):
    p = make_story(script=TWO_CH)
    b = Scripted(list(_two_chapter_replies()))
    board = run_board(p, b)
    assert board.beats[3].cast == ["walls"]
    assert "walls" not in b.calls[0][1] and "walls" in b.calls[1][1]
    assert p.cast()["walls"].description == "stone"


def test_pending_stub_same_kind_merged(make_story):
    p = make_story(script=TWO_CH)
    again = {"id": "walls", "kind": "place", "name": "Other", "description": "x"}
    run_board(p, Scripted(list(_two_chapter_replies(again))))
    assert p.cast()["walls"].name == "Walls"


def test_pending_stub_different_kind_is_problem(make_story):
    p = make_story(script=TWO_CH)
    first, second = _two_chapter_replies({"id": "walls", "kind": "character", "name": "W", "description": ""})
    b = Scripted([first, second, second])
    with pytest.raises(BoardProblem) as e:
        run_board(p, b)
    assert any("walls" in m and "already" in m for m in e.value.problems)
    assert p.storyboard() is None and "walls" not in p.cast()


# --- descriptions for speakers and blank entries -----------------------------------------

def test_brain_stub_fills_speaker_description(make_story):
    p = make_story(script=SCRIPT)
    good = good_chunk1()
    good.cast = [CastStub("old_tom", "character", "Tom the Elder", "grey beard, leather apron")]
    run_board(p, Scripted([raw_of(good), raw_of(CH2)]))
    tom = p.cast()["old_tom"]
    assert tom.description == "grey beard, leather apron" and tom.name == "Old Tom" and tom.kind == "character"


def test_brain_stub_fills_blank_on_disk_description_only(make_story):
    p = make_story(script=SCRIPT)
    p.write_cast_if_absent("old_tom", CastEntry(kind="character", name="Tom", sheet="s002"))
    good = good_chunk1()
    good.cast = [CastStub("old_tom", "character", "Other Name", "grey beard")]
    run_board(p, Scripted([raw_of(good), raw_of(CH2)]))
    assert p.cast()["old_tom"] == CastEntry(kind="character", name="Tom", description="grey beard", sheet="s002")


def test_brain_stub_fills_blank_pending_description(make_story):
    p = make_story(script=TWO_CH)
    first, second = _two_chapter_replies({"id": "walls", "kind": "place", "name": "Other", "description": "stone"})
    first["cast"][0]["description"] = ""
    seen = []

    class Seeing(Scripted):
        def draft(self, chunk, cast, story, problems):
            seen.append({cid: e.description for cid, e in cast.items()})
            return super().draft(chunk, cast, story, problems)

    run_board(p, Seeing([first, second]))
    assert seen[1]["walls"] == ""
    assert p.cast()["walls"].description == "stone" and p.cast()["walls"].name == "Walls"


def test_later_chunks_see_filled_description(make_story):
    p = make_story(script="## A\nOLD TOM: One here.\n\n## B\nOLD TOM: Two here.\n")
    seen = []

    class Seeing(Scripted):
        def draft(self, chunk, cast, story, problems):
            seen.append(cast["old_tom"].description)
            return super().draft(chunk, cast, story, problems)

    first = {"beats": [{"units": ["u001"], "kind": "card", "picture": "", "cast": [], "move": "still"},
                       {"units": ["u002"], "kind": "image", "picture": "p", "cast": ["old_tom"], "move": "still"}],
             "cast": [{"id": "old_tom", "kind": "character", "name": "Old Tom", "description": "grey beard"}]}
    second = {"beats": [{"units": ["u003"], "kind": "card", "picture": "", "cast": [], "move": "still"},
                        {"units": ["u004"], "kind": "image", "picture": "p", "cast": ["old_tom"], "move": "still"}],
              "cast": [{"id": "old_tom", "kind": "character", "name": "Old Tom", "description": "bald"}]}
    run_board(p, Seeing([first, second]))
    assert seen == ["", "grey beard"]
    assert p.cast()["old_tom"].description == "grey beard"


def test_failed_board_fills_nothing(make_story):
    p = make_story(script=SCRIPT)
    p.write_cast_if_absent("old_tom", CastEntry(kind="character", name="Old Tom"))
    bad = good_chunk1()
    bad.beats[2].picture = ""
    bad.cast = [CastStub("old_tom", "character", "Old Tom", "grey beard")]
    with pytest.raises(BoardProblem):
        run_board(p, Scripted([raw_of(bad), raw_of(bad)]))
    assert p.cast()["old_tom"].description == ""


def test_rerun_keeps_previous_storyboard(make_story):
    p = make_story(script=ONE_CHAPTER)
    run_board(p, FakeBoarder())
    assert not (p.root / "storyboard.prev.yaml").exists()
    edited = p.storyboard_path.read_text(encoding="utf-8").replace("Hello there", "Hand edited")
    p.storyboard_path.write_text(edited, encoding="utf-8")
    run_board(p, FakeBoarder())
    assert (p.root / "storyboard.prev.yaml").read_text(encoding="utf-8") == edited
    assert "Hand edited" not in p.storyboard_path.read_text(encoding="utf-8")


def test_draft_chunk_passes_previous_only_when_given():
    from storykit.board import _draft_chunk
    from storykit.models import Story
    from storykit.script import parse_script

    class OldStyle:                      # a boarder written before `previous` existed
        name = "old"

        def draft(self, chunk, cast, story, problems):
            return {"beats": [{"units": [u.id for u in chunk if u.kind == "speech"], "kind": "image",
                               "picture": "p", "cast": [], "move": "still"}], "cast": []}

    chunk = parse_script("# T\n\nOne.\n", {}).units[1:]
    assert _draft_chunk(OldStyle(), chunk, {}, Story(title="T"), "normal").beats[0].picture == "p"
    fake = __import__("storykit.brain.boarder", fromlist=["FakeBoarder"]).FakeBoarder()
    _draft_chunk(fake, chunk, {}, Story(title="T"), "normal", previous=[])
    assert fake.previous == [[]]
