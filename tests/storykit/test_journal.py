import json
import os

import pytest

from storykit import journal
from storykit.journal import Step, link_tree, new_stage, pending, run_journal, write_journal
from storykit.project import StoryError


def make_root(tmp_path):
    root = tmp_path / "story"
    (root / "beats" / "b001").mkdir(parents=True)
    (root / "beats" / "b001" / "i001.png").write_text("old picture")
    (root / "storyboard.yaml").write_text("old board\n")
    (root / "music" / "c02").mkdir(parents=True)
    (root / "music" / "c02" / "m001.wav").write_text("cue two")
    stage = new_stage(root, "20261007T000000")
    (stage / "beats" / "b002").mkdir(parents=True)
    (stage / "beats" / "b002" / "i001.png").write_text("carried picture")
    (stage / "storyboard.yaml").write_text("new board\n")
    steps = [Step("rename", "beats", "beats.prev-20261007T000000"),
             Step("rename", f"{stage.name}/beats", "beats"),
             Step("rename", "music/c02", "music/.renumber-x/c02"),
             Step("rename", "music/.renumber-x/c02", "music/c01"),
             Step("rmdir", "music/.renumber-x"),
             Step("copy", "storyboard.yaml", "storyboard.prev.yaml"),
             Step("replace", f"{stage.name}/storyboard.yaml", "storyboard.yaml")]
    write_journal(stage, steps)
    return root, stage, len(steps)


def check_done(root):
    assert (root / "beats" / "b002" / "i001.png").read_text() == "carried picture"
    assert (root / "beats.prev-20261007T000000" / "b001" / "i001.png").read_text() == "old picture"
    assert (root / "music" / "c01" / "m001.wav").read_text() == "cue two"
    assert not (root / "music" / "c02").exists() and not (root / "music" / ".renumber-x").exists()
    assert (root / "storyboard.yaml").read_text() == "new board\n"
    assert (root / "storyboard.prev.yaml").read_text() == "old board\n"
    assert pending(root) is None and not list(root.glob(".reboard-*"))


def test_journal_runs_and_cleans_up(tmp_path):
    root, stage, _ = make_root(tmp_path)
    assert pending(root) == stage
    run_journal(root, stage)
    check_done(root)


@pytest.mark.parametrize("crash_at", range(7))
def test_journal_survives_a_crash_at_every_step(tmp_path, monkeypatch, crash_at):
    root, stage, n = make_root(tmp_path)
    real, calls = journal._apply, {"n": 0}

    def flaky(r, step):
        if calls["n"] == crash_at:
            real(r, step)                       # the step happens, the progress record doesn't
            raise KeyboardInterrupt
        calls["n"] += 1
        real(r, step)
    monkeypatch.setattr(journal, "_apply", flaky)
    with pytest.raises(KeyboardInterrupt):
        run_journal(root, stage)
    monkeypatch.setattr(journal, "_apply", real)
    assert pending(root) == stage
    run_journal(root, stage)
    check_done(root)


def test_rename_refuses_to_overwrite(tmp_path):
    root, stage, _ = make_root(tmp_path)
    (root / "beats.prev-20261007T000000").mkdir()
    with pytest.raises(StoryError, match="already exists"):
        run_journal(root, stage)
    assert json.loads((stage / "journal.json").read_text())["done"] == 0


def test_link_tree_hard_links(tmp_path):
    (tmp_path / "a" / "x").mkdir(parents=True)
    (tmp_path / "a" / "x" / "f.png").write_text("data")
    link_tree(tmp_path / "a", tmp_path / "b")
    assert os.stat(tmp_path / "a" / "x" / "f.png").st_ino == os.stat(tmp_path / "b" / "x" / "f.png").st_ino


def test_stage_names_and_unjournaled_leftovers(tmp_path):
    root = tmp_path / "s"
    root.mkdir()
    a, b = new_stage(root, "T"), new_stage(root, "T")
    assert (a.name, b.name) == (".reboard-T", ".reboard-T-2")
    journal.discard_unjournaled(root)
    assert not a.exists() and not b.exists() and pending(root) is None
