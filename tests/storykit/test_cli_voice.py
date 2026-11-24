import pytest
from typer.testing import CliRunner

from storykit.cli import app
from storykit.models import LineTake
from storykit.project import StoryProject

from .test_cli_images import SCRIPT, fakes, boarded  # noqa: F401

runner = CliRunner()


@pytest.fixture
def ready(boarded):  # noqa: F811
    assert runner.invoke(app, ["cast", "--no-sheets", "--count", "1", "-p", str(boarded)]).exit_code == 0
    p = StoryProject.load(boarded)
    for cid, e in p.cast().items():
        if e.kind != "place" and (p.voice_dir(cid)).is_dir():
            r = runner.invoke(app, ["approve", "voice", cid, "a001", "-p", str(boarded)])
            assert r.exit_code == 0, r.output
    return boarded


def line_beats(p):
    return [b for b in p.storyboard().beats if b.lines]


def test_voice_all(ready):
    r = runner.invoke(app, ["voice", "-p", str(ready)])
    assert r.exit_code == 0, r.output
    p = StoryProject.load(ready)
    assert all(ln.take == "t001" for b in line_beats(p) for ln in b.lines)
    assert "minutes" in r.output
    again = runner.invoke(app, ["voice", "-p", str(ready)])
    assert again.exit_code == 0 and "skipped" in again.output


def test_unapproved_voice_exit_2(boarded):
    r = runner.invoke(app, ["voice", "-p", str(boarded)])
    assert r.exit_code == 2 and "voice" in r.output


def test_beat_filter(ready):
    p = StoryProject.load(ready)
    first = line_beats(p)[0].id
    assert runner.invoke(app, ["voice", "--beat", first, "-p", str(ready)]).exit_code == 0
    p = StoryProject.load(ready)
    assert line_beats(p)[0].lines[0].take == "t001"
    assert all(ln.take is None for b in line_beats(p)[1:] for ln in b.lines)


def test_reroll_line_and_pick(ready):
    assert runner.invoke(app, ["voice", "-p", str(ready)]).exit_code == 0
    p = StoryProject.load(ready)
    bid = line_beats(p)[0].id
    r = runner.invoke(app, ["reroll", bid, "--line", "1", "-p", str(ready)])
    assert r.exit_code == 0, r.output
    p = StoryProject.load(ready)
    assert line_beats(p)[0].lines[0].take == "t002"
    r = runner.invoke(app, ["pick", bid, "t001", "--line", "1", "-p", str(ready)])
    assert r.exit_code == 0, r.output
    assert StoryProject.load(ready).storyboard().beats[0] is not None
    assert line_beats(StoryProject.load(ready))[0].lines[0].take == "t001"
    assert runner.invoke(app, ["reroll", bid, "-p", str(ready)]).exit_code == 2


def test_pick_without_line(ready):
    p = StoryProject.load(ready)
    bid = next(b.id for b in line_beats(p) if len(b.lines) > 1)
    assert runner.invoke(app, ["voice", "-p", str(ready)]).exit_code == 0
    r = runner.invoke(app, ["pick", bid, "t001", "-p", str(ready)])
    assert r.exit_code == 2 and "--line" in r.output
    r = runner.invoke(app, ["pick", bid, "t001", "--line", "2", "-p", str(ready)])
    assert r.exit_code == 0, r.output

    def one(b):
        b.lines[:] = b.lines[:1]
    p.update_beat(bid, one)
    r = runner.invoke(app, ["pick", bid, "t001", "-p", str(ready)])
    assert r.exit_code == 0, r.output
