import json
import threading

import pytest

from filmkit.brain.runner import RunnerStats
from storykit.models import Beat, Card, CastEntry, ImageTake, Storyboard
from storykit.project import StoryError, StoryProject, sha256_file


def _board():
    return Storyboard(script_hash="h", beats=[
        Beat(id="b001", kind="image", picture="a hill", hold=2),
        Beat(id="b002", kind="card", card=Card(type="chapter", title="C")),
    ])


def test_load_missing(tmp_path):
    with pytest.raises(StoryError) as e:
        StoryProject.load(tmp_path / "nope")
    assert "story.yaml" in str(e.value)


def test_load_invalid(tmp_path):
    (tmp_path / "story.yaml").write_text("title: T\nbogus: 1\n")
    with pytest.raises(StoryError) as e:
        StoryProject.load(tmp_path)
    assert "story.yaml: bogus:" in str(e.value)
    (tmp_path / "story.yaml").write_text("- a\n- b\n")
    with pytest.raises(StoryError):
        StoryProject.load(tmp_path)


def test_paths(make_story):
    p = make_story()
    r = p.root
    assert p.script_path == r / "script.md" and p.brief_path == r / "brief.md"
    assert p.sources_path == r / "sources.md" and p.storyboard_path == r / "storyboard.yaml"
    assert p.export_dir == r / "export" and p.logs_dir == r / "logs"
    assert p.cast_dir("ann") == r / "cast/ann" and p.voice_dir("ann") == r / "cast/ann/voice"
    assert p.sheet_path("ann") == r / "cast/ann/sheet.png"
    assert p.beat_images_dir("b001") == r / "beats/b001/images"
    assert p.line_dir("b001", 2) == r / "beats/b001/lines/2"


def test_sha256_file(tmp_path):
    assert sha256_file(tmp_path / "x") is None
    (tmp_path / "x").write_bytes(b"abc")
    assert sha256_file(tmp_path / "x") == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"


def test_cast_ordering_and_invalid(make_story):
    p = make_story()
    assert p.cast() == {}
    assert p.write_cast_if_absent("zed", CastEntry(kind="place", name="Z"))
    assert p.write_cast_if_absent("ann", CastEntry(kind="character", name="A"))
    assert list(p.cast()) == ["ann", "zed"]
    (p.cast_dir("bad")).mkdir(parents=True)
    (p.cast_dir("bad") / "cast.yaml").write_text("kind: nope\n")
    with pytest.raises(StoryError) as e:
        p.cast()
    assert "bad" in str(e.value)


def test_write_cast_if_absent_never_overwrites(make_story):
    p = make_story()
    assert p.write_cast_if_absent("ann", CastEntry(kind="character", name="A", description="one"))
    assert not p.write_cast_if_absent("ann", CastEntry(kind="character", name="A", description="two"))
    assert p.cast()["ann"].description == "one"


def test_set_cast_sheet_keeps_hand_edit(make_story):
    p = make_story()
    p.write_cast_if_absent("ann", CastEntry(kind="character", name="A", description="one"))
    f = p.cast_dir("ann") / "cast.yaml"
    f.write_text(f.read_text().replace("one", "hand edited"))
    p.set_cast_sheet("ann", "s002")
    e = p.cast()["ann"]
    assert e.sheet == "s002" and e.description == "hand edited"
    with pytest.raises(StoryError):
        p.set_cast_sheet("ghost", "s001")


def test_storyboard_roundtrip(make_story):
    p = make_story()
    assert p.storyboard() is None
    p.save_storyboard(_board())
    assert p.storyboard() == _board()


def test_update_beat(make_story):
    p = make_story()
    p.save_storyboard(_board())
    b = p.update_beat("b001", lambda b: setattr(b, "image", "i001"))
    assert b.image == "i001" and p.storyboard().beats[0].image == "i001"
    with pytest.raises(StoryError, match="no beat 'b099'"):
        p.update_beat("b099", lambda b: None)


def test_update_beat_invalid_result_not_written(make_story):
    p = make_story()
    p.save_storyboard(_board())
    with pytest.raises(StoryError):
        p.update_beat("b001", lambda b: setattr(b, "picture", " "))
    assert p.storyboard().beats[0].picture == "a hill"


def test_update_beat_concurrent(make_story):
    p = make_story()
    board = Storyboard(script_hash="h", beats=[Beat(id="b001", kind="image", picture="x", hold=2)])
    p.save_storyboard(board)
    def bump(_):
        p.update_beat("b001", lambda b: b.cast.append("c"))
    ts = [threading.Thread(target=bump, args=(i,)) for i in range(2)]
    # cast limit is 3; two appends fit
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert p.storyboard().beats[0].cast == ["c", "c"]


def test_next_id(tmp_path):
    assert StoryProject.next_id(None, tmp_path / "none", "i") == "i001"
    (tmp_path / "i001.yaml").write_text("x")
    (tmp_path / "i004.yaml").write_text("x")
    (tmp_path / "i002.png.tmp").write_text("x")
    (tmp_path / "notes.txt").write_text("x")
    assert StoryProject.next_id(None, tmp_path, "i") == "i005"


def _take(tid="i001", beat="b001"):
    return ImageTake(take_id=tid, beat=beat, prompt="p", negative="n", seed=1, template="t", width=1,
                     height=1, inputs_hash="h", created="c")


def test_records(make_story):
    p = make_story()
    d = p.beat_images_dir("b001")
    assert p.records(d, ImageTake) == []
    p.write_record(d, _take("i002"), "i002")
    p.write_record(d, _take("i001"), "i001")
    (d / "i001.png").write_bytes(b"x")
    (d / "readme.yaml").write_text("junk")
    assert [t.take_id for t in p.records(d, ImageTake)] == ["i001", "i002"]


def test_corrupt_record(make_story):
    p = make_story()
    d = p.beat_images_dir("b001")
    d.mkdir(parents=True)
    (d / "i001.yaml").write_text("take_id: i001\n")
    with pytest.raises(StoryError) as e:
        p.records(d, ImageTake)
    assert "i001.yaml" in str(e.value)


def test_usage(make_story):
    p = make_story()
    assert p.usage_totals() == {"calls": 0, "seconds": 0.0, "cost_usd": 0.0}
    p.log_usage("write", None)
    assert not (p.logs_dir / "usage.jsonl").exists()
    p.log_usage("write", RunnerStats(calls=2, seconds=1.5, cost_usd=0.25))
    p.log_usage("board", RunnerStats(calls=1, seconds=0.5, cost_usd=0.5))
    line = json.loads((p.logs_dir / "usage.jsonl").read_text().splitlines()[0])
    assert set(line) == {"command", "time", "calls", "seconds", "cost_usd"} and line["command"] == "write"
    assert p.usage_totals() == {"calls": 3, "seconds": 2.0, "cost_usd": 0.75}
