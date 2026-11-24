import pytest

from storykit import carry as carry_mod
from storykit.carry import narration_key, plan_carry
from storykit.models import Beat, Card, ImageTake, Line, LineTake, Storyboard
from storykit.project import StoryError

NOW = "2026-10-07T00:00:00+00:00"


@pytest.fixture(autouse=True)
def fake_hashes(monkeypatch):
    monkeypatch.setattr(carry_mod, "current_image_hash", lambda p, b: f"img:{b.picture}|{','.join(b.cast)}")

    def line_hash(p, b, n):
        line = b.lines[n - 1]
        if line.speaker == "mute":
            raise StoryError("mute: no voice")
        return f"line:{line.speaker}:{line.text}"
    monkeypatch.setattr(carry_mod, "current_line_hash", line_hash)


def img(bid, picture, *, lines=(), image=None, cast=(), overlay=None, move="push_in"):
    return Beat(id=bid, kind="image", units=["u001"], picture=picture, cast=list(cast), move=move, overlay=overlay,
                image=image, hold=None if lines else 2.0,
                lines=[Line(speaker=s, text=t, take=k) for s, t, k in lines])


def image_take(p, bid, tid, h):
    p.write_record(p.beat_images_dir(bid), ImageTake(take_id=tid, beat=bid, file=f"{tid}.png", prompt="x",
                   negative="n", seed=1, template="t", width=8, height=8, inputs_hash=h, verdict="pass",
                   created=NOW), tid)


def line_take(p, bid, n, tid, h):
    p.write_record(p.line_dir(bid, n), LineTake(take_id=tid, beat=bid, line=n, file=f"{tid}.wav", text_sent="x",
                   seed=1, engine="e", inputs_hash=h, verdict="pass", created=NOW), tid)


def board(*beats):
    return Storyboard(script_hash="h", beats=list(beats))


def test_picture_follows_its_fingerprint_and_pick_is_kept_when_current(make_story):
    p = make_story()
    old = board(img("b001", "a fort", image="i002", lines=[("narrator", "It rose.", "t001")]),
                img("b002", "a river", image="i001", lines=[("narrator", "It ran.", "t001")]))
    image_take(p, "b001", "i001", "img:old fort|")          # stale take
    image_take(p, "b001", "i002", "img:a fort|")
    image_take(p, "b002", "i001", "img:a river|")
    line_take(p, "b001", 1, "t001", "line:narrator:It rose.")
    new = board(img("b001", "a meadow", lines=[("narrator", "New words.", None)]),
                img("b002", "a fort", lines=[("narrator", "It rose.", None)]),
                img("b003", "a river", lines=[("narrator", "It ran faster.", None)]))
    c = plan_carry(p, old, new, reused={}, paired_old={})
    assert c.image_dirs == {"b002": "b001", "b003": "b002"}
    assert [b.image for b in c.board.beats] == [None, "i002", "i001"]
    assert c.line_dirs == {("b002", 1): ("b001", 1)}
    assert [ln.take for b in c.board.beats for ln in b.lines] == [None, "t001", None]
    assert (c.pictures_kept, c.pictures_total, c.lines_kept, c.lines_total) == (2, 3, 1, 3)
    assert c.beat_map == {"b001": "b002", "b002": "b003"}


def test_stale_pick_is_dropped_but_folder_still_carried(make_story):
    p = make_story()
    old = board(img("b001", "a fort", image="i001", lines=[("narrator", "It rose.", None)]))
    image_take(p, "b001", "i001", "img:old fort|")
    image_take(p, "b001", "i002", "img:a fort|")
    c = plan_carry(p, old, board(img("b001", "a fort", lines=[("narrator", "It rose.", None)])), {}, {})
    assert c.image_dirs == {"b001": "b001"} and c.board.beats[0].image is None


def test_same_narration_restores_the_old_picture(make_story):
    p = make_story()
    old = board(img("b001", "a stone fort", cast=["fort"], move="pan_left", overlay="1453",
                    lines=[("narrator", "The fortress rose.", None)]))
    image_take(p, "b001", "i001", "img:a stone fort|fort")
    new = board(img("b001", "the brain rewrote this", overlay=" 1453 ",
                    lines=[("narrator", "The  fortress rose.", None)]))
    c = plan_carry(p, old, new, {}, {})
    b = c.board.beats[0]
    assert (b.picture, b.cast, b.move) == ("a stone fort", ["fort"], "pan_left")
    assert c.image_dirs == {"b001": "b001"}


def test_restore_prefers_the_paired_chapter_and_claims_once(make_story):
    p = make_story()
    lines = [("narrator", "Again.", None)]
    old = board(img("b001", "first", lines=lines), img("b002", "second", lines=lines))
    new = board(img("b001", "x", lines=lines), img("b002", "y", lines=lines))
    c = plan_carry(p, old, new, {}, paired_old={"b001": ["b002"]})
    assert [b.picture for b in c.board.beats] == ["second", "first"]


def test_reused_beats_map_first_and_keep_their_takes(make_story):
    p = make_story()
    old = board(img("b001", "a fort", image="i001", lines=[("narrator", "It rose.", "t001")]))
    image_take(p, "b001", "i001", "img:a fort|")
    line_take(p, "b001", 1, "t001", "line:narrator:It rose.")
    new = board(img("b005", "a fort", lines=[("narrator", "It rose.", None)]))
    c = plan_carry(p, old, new, reused={"b005": "b001"}, paired_old={})
    assert c.beat_map == {"b001": "b005"} and c.image_dirs == {"b005": "b001"}
    assert c.board.beats[0].image == "i001" and c.board.beats[0].lines[0].take == "t001"


def test_one_folder_per_fingerprint_and_unvoiced_speakers(make_story):
    p = make_story()
    old = board(img("b001", "a fort", lines=[("mute", "Hm.", None)]))
    image_take(p, "b001", "i001", "img:a fort|")
    line_take(p, "b001", 1, "t001", "line:mute:Hm.")
    new = board(img("b001", "a fort", lines=[("mute", "Hm.", None)]),
                img("b002", "a fort", lines=[("narrator", "Other.", None)]))
    c = plan_carry(p, old, new, {}, {})
    assert c.image_dirs == {"b001": "b001"} and c.line_dirs == {}


def test_card_lines_carry_too(make_story):
    p = make_story()
    card = lambda bid, take: Beat(id=bid, kind="card", units=["u001"], card=Card(type="chapter", title="One"),
                                  lines=[Line(speaker="narrator", text="Chapter one.", take=take)])
    line_take(p, "b001", 1, "t004", "line:narrator:Chapter one.")
    c = plan_carry(p, board(card("b001", "t004")), board(card("b002", None)), {}, {})
    assert c.line_dirs == {("b002", 1): ("b001", 1)} and c.board.beats[0].lines[0].take == "t004"
    assert c.pictures_total == 0


def test_narration_key():
    assert narration_key(img("b001", "x")) is None                          # no lines
    assert narration_key(img("b001", "x", lines=[("narrator", " a  b ", None)])) == ("", (("narrator", "a b"),))
