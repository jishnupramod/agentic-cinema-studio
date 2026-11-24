import os

import pytest
import yaml
from typer.testing import CliRunner

from storykit import journal
from storykit.brain.boarder import FakeBoarder
from storykit.cli import app
from storykit.project import StoryError, StoryProject
from storykit.reboard import CHANGED_WHILE, board_story

SCRIPT = ("# The Fall\n\n## One\n\nThe fortress rose. It cut the strait.\n\n"
          "## Two\n\nThe river ran red. The siege ended.\n")


class KeepingBoarder(FakeBoarder):
    """A careful brain: an image beat at the same position as a previous image beat keeps its picture."""

    def draft(self, chunk, cast, story, problems, previous=None):
        out = super().draft(chunk, cast, story, problems, previous)
        old = [b for b in previous or [] if b.kind == "image"]
        new = [b for b in out["beats"] if b["kind"] == "image"]
        for nb, ob in zip(new, old):
            nb.update(picture=ob.picture, cast=list(ob.cast), move=ob.move)
        return out


@pytest.fixture
def made(voiced):
    """The two-chapter story, voiced and drawn with the fakes (music and sound off: their remap has its own tests)."""
    d = voiced
    cfg = yaml.safe_load((d / "story.yaml").read_text())
    cfg["music"] = {"enabled": False}
    cfg["sound"] = {"enabled": False}
    (d / "story.yaml").write_text(yaml.safe_dump(cfg))
    r = CliRunner().invoke(app, ["images", "-p", str(d)])
    assert r.exit_code == 0, r.output
    return d


def edit(d, old, new):
    path = d / "script.md"
    text = path.read_text()
    assert old in text
    path.write_text(text.replace(old, new))


def takes(d):
    return sorted(str(p.relative_to(d / "beats")) for p in (d / "beats").rglob("*.yaml"))


def test_unchanged_script_changes_nothing(made):
    p, fake = StoryProject.load(made), FakeBoarder()
    before = (made / "storyboard.yaml").read_text()
    r = board_story(p, fake)
    assert r.mode == "unchanged" and r.summary() == "the storyboard is up to date" and fake.calls == 0
    assert (made / "storyboard.yaml").read_text() == before and not list(made.glob("beats.prev-*"))


def test_comment_only_edit_reuses_everything(made):
    p, fake = StoryProject.load(made), FakeBoarder()
    old = p.storyboard()
    edit(made, "## Two", "<!-- a note -->\n\n## Two")
    r = board_story(p, fake)
    assert r.mode == "keep" and fake.calls == 0
    assert (r.chapters_reused, r.chapters_total) == (3, 3)          # the opening, One, Two
    assert (r.pictures_kept, r.lines_kept) == (r.pictures_total, r.lines_total)
    new = StoryProject.load(made).storyboard()
    assert [(b.id, b.picture, b.image, [ln.take for ln in b.lines]) for b in new.beats] == \
        [(b.id, b.picture, b.image, [ln.take for ln in b.lines]) for b in old.beats]
    assert new.script_hash != old.script_hash and list(made.glob("beats.prev-*"))
    assert not list(made.glob(".reboard-*"))


def test_reordered_chapters_keep_their_takes(made):
    p = StoryProject.load(made)
    old = p.storyboard()
    text = (made / "script.md").read_text()
    one, two = text.split("## Two")
    (made / "script.md").write_text(one.replace("## One", "## Two" + two.rstrip("\n") + "\n\n## One"))
    fake = FakeBoarder()
    r = board_story(p, fake)
    assert fake.calls == 0 and r.chapters_reused == 3 and r.pictures_kept == r.pictures_total
    new = StoryProject.load(made).storyboard()
    by_text = lambda board: {ln.text: ln.take for b in board.beats for ln in b.lines}
    assert by_text(new) == by_text(old)
    first_picture = next(b for b in new.beats if b.kind == "image")
    assert first_picture.picture == next(b for b in old.beats if b.kind == "image" and "river" in b.lines[0].text).picture
    assert (made / "beats" / first_picture.id / "images" / f"{first_picture.image}.png").is_file()


def test_wording_fix_keeps_the_picture_and_revoices_one_line(made):
    p = StoryProject.load(made)
    edit(made, "The siege ended.", "The long siege ended.")
    boarder = KeepingBoarder()
    r = board_story(p, boarder)
    assert boarder.calls == 1 and boarder.previous[0] is not None        # chapter Two, with its previous beats
    assert r.pictures_kept == r.pictures_total
    assert r.lines_total - r.lines_kept == 1
    new = StoryProject.load(made).storyboard()
    changed = [ln for b in new.beats for ln in b.lines if "long siege" in ln.text]
    assert len(changed) == 1 and changed[0].take is None


def test_added_sentence_gets_a_new_beat_only(made):
    p = StoryProject.load(made)
    edit(made, "The siege ended.", "The siege ended. A new empire began in the east with a young sultan.")
    r = board_story(p, KeepingBoarder())
    assert r.mode == "keep" and r.lines_kept >= r.lines_total - 1
    assert "pictures" in r.summary() and "to make" in r.summary()


def test_story_without_chapters_is_redrafted_with_previous_beats(tmp_path, monkeypatch):
    for v in ("FILMKIT_FAKE", "FILMKIT_FAKE_VOICE", "FILMKIT_FAKE_BRAIN"):
        monkeypatch.setenv(v, "1")
    d, src = tmp_path / "s", tmp_path / "src.md"
    src.write_text("# Tiny\n\nThe fortress rose. It cut the strait.\n\n[1453]\n\nThe river ran red.\n")
    runner = CliRunner()
    for args in (["new", str(d), "--script", str(src), "--title", "Tiny", "--no-music", "--no-sound"],
                 ["board", "-p", str(d)], ["cast", "--no-sheets", "--count", "1", "-p", str(d)],
                 ["approve", "voice", "narrator", "a001", "-p", str(d)], ["voice", "-p", str(d)],
                 ["images", "-p", str(d)]):
        r = runner.invoke(app, args)
        assert r.exit_code == 0, (args, r.output)
    edit(d, "The river ran red.", "The river ran red. The siege ended.")
    boarder = KeepingBoarder()
    r = board_story(StoryProject.load(d), boarder)
    assert boarder.calls == 1 and boarder.previous[0]
    assert r.chapters_reused == 0 and r.pictures_kept >= 1 and r.lines_kept >= 1


def test_interrupted_reboard_is_finished(made, monkeypatch):
    p = StoryProject.load(made)
    edit(made, "## Two", "<!-- note -->\n\n## Two")
    real, calls = journal._apply, {"n": 0}

    def crash(root, step):
        calls["n"] += 1
        if calls["n"] == 2:
            raise KeyboardInterrupt
        real(root, step)
    monkeypatch.setattr(journal, "_apply", crash)
    with pytest.raises(KeyboardInterrupt):
        board_story(p, FakeBoarder())
    monkeypatch.setattr(journal, "_apply", real)
    assert journal.pending(made) is not None
    r = board_story(StoryProject.load(made), FakeBoarder())
    assert r.mode == "finished" and journal.pending(made) is None
    board = StoryProject.load(made).storyboard()
    for b in board.beats:
        if b.image:
            assert (made / "beats" / b.id / "images" / f"{b.image}.png").is_file()


def test_storyboard_changed_while_drafting_is_refused(made):
    p = StoryProject.load(made)
    edit(made, "The siege ended.", "The long siege ended.")

    class Meddling(FakeBoarder):
        def draft(self, *a, **k):
            path = made / "storyboard.yaml"
            path.write_text(path.read_text() + "\n")        # a pick landing mid-draft
            return super().draft(*a, **k)
    before = takes(made)
    with pytest.raises(StoryError, match=CHANGED_WHILE):
        board_story(p, Meddling())
    assert takes(made) == before and not list(made.glob(".reboard-*")) and not list(made.glob("beats.prev-*"))


def test_carried_sidecars_name_their_new_beat(made):
    p = StoryProject.load(made)
    text = (made / "script.md").read_text()
    one, two = text.split("## Two")
    (made / "script.md").write_text(one.replace("## One", "## Two" + two.rstrip("\n") + "\n\n## One"))
    board_story(p, FakeBoarder())
    for f in (made / "beats").rglob("*.yaml"):
        data = yaml.safe_load(f.read_text())
        assert data["beat"] == f.relative_to(made / "beats").parts[0]
        if "line" in data:
            assert str(data["line"]) == f.parent.name
        assert os.stat(f).st_nlink == 1                        # rewritten, no longer shared with beats.prev-*


def test_heading_first_story_keeps_its_music_on_a_comment_edit(tmp_path, monkeypatch):
    """No opening before the first heading: One is c01 and Two is c02, before and after the edit."""
    for v in ("FILMKIT_FAKE", "FILMKIT_FAKE_VOICE", "FILMKIT_FAKE_BRAIN"):
        monkeypatch.setenv(v, "1")
    d, src = tmp_path / "s", tmp_path / "src.md"
    src.write_text(SCRIPT.removeprefix("# The Fall\n\n"))
    runner = CliRunner()
    for args in (["new", str(d), "--script", str(src), "--title", "Tiny", "--no-music", "--no-sound"],
                 ["board", "-p", str(d)]):
        r = runner.invoke(app, args)
        assert r.exit_code == 0, (args, r.output)
    (d / "music.yaml").write_text(yaml.safe_dump({"cues": [
        {"id": "c01", "chapter": "One", "tags": "piano", "bpm": 80, "key": "D minor"},
        {"id": "c02", "chapter": "Two", "tags": "strings", "bpm": 70, "key": "A minor"}]}))
    for cid in ("c01", "c02"):
        (d / "music" / cid).mkdir(parents=True)
        (d / "music" / cid / "m001.yaml").write_text(cid)
    (d / "music" / "picks.yaml").write_text("c01: m001\nc02: m001\n")
    plan = yaml.safe_load((d / "music.yaml").read_text())
    edit(d, "## Two", "<!-- a note -->\n\n## Two")
    r = board_story(StoryProject.load(d), FakeBoarder())
    assert r.mode == "keep" and r.music_removed == []
    assert yaml.safe_load((d / "music.yaml").read_text()) == plan
    assert [(d / "music" / c / "m001.yaml").read_text() for c in ("c01", "c02")] == ["c01", "c02"]
    assert yaml.safe_load((d / "music" / "picks.yaml").read_text()) == {"c01": "m001", "c02": "m001"}
    assert not list((d / "music").glob(".prev-*"))


def test_fresh_redraws_everything(made):
    r = board_story(StoryProject.load(made), FakeBoarder(), fresh=True)
    assert r.mode == "fresh" and r.pictures_kept == 0
    assert not list((made / "beats").rglob("*.yaml")) and list(made.glob("beats.prev-*"))


def test_sound_and_music_follow_a_reorder(made):
    p = StoryProject.load(made)
    old = p.storyboard()
    images = [b for b in old.beats if b.kind == "image"]
    (made / "sound.yaml").write_text(yaml.safe_dump({
        "ambience": [{"id": "a01", "first": images[0].id, "last": images[0].id, "prompt": "wind"}],
        "effects": [{"id": "e01", "beat": images[-1].id, "at": 1.0, "seconds": 2, "prompt": "a knock"}]}))
    (made / "sound" / "a01").mkdir(parents=True)
    (made / "sound" / "a01" / "x001.yaml").write_text("x")
    (made / "sound" / "picks.yaml").write_text("a01: x001\n")
    (made / "music.yaml").write_text(yaml.safe_dump({"cues": [
        {"id": "c01", "chapter": "One", "tags": "piano", "bpm": 80, "key": "D minor"},
        {"id": "c02", "chapter": "Two", "tags": "strings", "bpm": 70, "key": "A minor"}]}))
    for cid in ("c01", "c02"):
        (made / "music" / cid).mkdir(parents=True)
        (made / "music" / cid / "m001.yaml").write_text(cid)
    (made / "music" / "picks.yaml").write_text("c01: m001\nc02: m001\n")
    text = (made / "script.md").read_text()
    one, two = text.split("## Two")
    (made / "script.md").write_text(one.replace("## One", "## Two" + two.rstrip("\n") + "\n\n## One"))
    board_story(p, FakeBoarder())
    new = StoryProject.load(made).storyboard()
    sound = yaml.safe_load((made / "sound.yaml").read_text())
    texts = {b.id: b.lines[0].text for b in new.beats if b.lines}
    assert texts[sound["ambience"][0]["first"]] == images[0].lines[0].text
    assert texts[sound["effects"][0]["beat"]] == images[-1].lines[0].text
    music = yaml.safe_load((made / "music.yaml").read_text())
    assert [(c["id"], c["chapter"]) for c in music["cues"]] == [("c01", "Two"), ("c02", "One")]
    assert (made / "music" / "c01" / "m001.yaml").read_text() == "c02"
    assert yaml.safe_load((made / "music" / "picks.yaml").read_text()) == {"c01": "m001", "c02": "m001"}
    assert (made / "music.prev.yaml").is_file() and (made / "sound.prev.yaml").is_file()


@pytest.fixture
def same_second(monkeypatch):
    """Every re-storyboard in the test runs in the same second."""
    from datetime import datetime as real
    from storykit import reboard

    class Frozen(real):
        @classmethod
        def now(cls, tz=None):
            return real(2026, 10, 7, 12, 0, 0, tzinfo=tz)
    monkeypatch.setattr(reboard, "datetime", Frozen)
    return "20261007T120000"


def test_two_reboards_in_one_second_both_commit(made, same_second):
    edit(made, "## Two", "<!-- a note -->\n\n## Two")
    assert board_story(StoryProject.load(made), FakeBoarder()).mode == "keep"
    edit(made, "<!-- a note -->", "<!-- another note -->")
    assert board_story(StoryProject.load(made), FakeBoarder()).mode == "keep"
    assert len(list(made.glob("beats.prev-*"))) == 2 and journal.pending(made) is None
    assert not list(made.glob(".reboard-*"))


def test_stray_cue_folder_in_the_way_is_moved_aside(made, same_second):
    (made / "music.yaml").write_text(yaml.safe_dump({"cues": [
        {"id": "c01", "chapter": "One", "tags": "piano", "bpm": 80, "key": "D minor"}]}))
    for cid in ("c01", "c02"):                            # c02 is a leftover folder the plan doesn't name
        (made / "music" / cid).mkdir(parents=True)
        (made / "music" / cid / "m001.yaml").write_text(cid)
    text = (made / "script.md").read_text()
    one, two = text.split("## Two")
    (made / "script.md").write_text(one.replace("## One", "## Two" + two.rstrip("\n") + "\n\n## One"))
    r = board_story(StoryProject.load(made), FakeBoarder())
    assert r.mode == "keep" and journal.pending(made) is None
    assert (made / "music" / "c02" / "m001.yaml").read_text() == "c01"           # One's cue, renumbered
    assert (made / "music" / f".prev-{same_second}" / "c02" / "m001.yaml").read_text() == "c02"
    assert [c["id"] for c in yaml.safe_load((made / "music.yaml").read_text())["cues"]] == ["c02"]


def test_a_removed_chapter_sets_its_cue_folder_and_pick_aside(made, same_second):
    (made / "music.yaml").write_text(yaml.safe_dump({"cues": [
        {"id": "c01", "chapter": "One", "tags": "piano", "bpm": 80, "key": "D minor"},
        {"id": "c02", "chapter": "Two", "tags": "strings", "bpm": 70, "key": "A minor"}]}))
    for cid in ("c01", "c02"):
        (made / "music" / cid).mkdir(parents=True)
        (made / "music" / cid / "m001.yaml").write_text(cid)
    (made / "music" / "picks.yaml").write_text("c01: m001\nc02: m001\n")
    text = (made / "script.md").read_text()
    (made / "script.md").write_text(text[:text.index("## Two")])
    r = board_story(StoryProject.load(made), FakeBoarder())
    assert r.music_removed == ["c02"]
    aside = made / "music" / f".prev-{same_second}"
    assert (aside / "c02" / "m001.yaml").read_text() == "c02"
    assert yaml.safe_load((aside / "picks.yaml").read_text()) == {"c02": "m001"}
    assert yaml.safe_load((made / "music" / "picks.yaml").read_text()) == {"c01": "m001"}


def test_a_path_in_the_way_is_refused_before_journaling(made, same_second, monkeypatch):
    from storykit import reboard
    monkeypatch.setattr(reboard, "_free_stamp", lambda root, stamp: stamp)   # force the collision
    (made / f"beats.prev-{same_second}").mkdir()
    edit(made, "## Two", "<!-- a note -->\n\n## Two")
    board, before = (made / "storyboard.yaml").read_text(), takes(made)
    with pytest.raises(StoryError, match=f"beats.prev-{same_second}"):
        board_story(StoryProject.load(made), FakeBoarder())
    assert journal.pending(made) is None and not list(made.glob(".reboard-*"))
    assert (made / "storyboard.yaml").read_text() == board and takes(made) == before
    assert not any((made / f"beats.prev-{same_second}").iterdir())
