import pytest
from typer.testing import CliRunner

from storykit.cli import app
from storykit.models import ImageTake
from storykit.project import StoryProject

runner = CliRunner()

SCRIPT = "# The Fall\n\n## One\n\n[1452 — Hisarı]\n\nThe fortress rose. It cut the strait.\n\nOLD TOM: We stay.\n"


@pytest.fixture(autouse=True)
def fakes(monkeypatch):
    for v in ("FILMKIT_FAKE", "FILMKIT_FAKE_VOICE", "FILMKIT_FAKE_BRAIN"):
        monkeypatch.setenv(v, "1")
    monkeypatch.delenv("FILMKIT_FAKE_BRAIN_FAIL", raising=False)


@pytest.fixture
def boarded(tmp_path):
    d = tmp_path / "s"
    src = tmp_path / "src.md"
    src.write_text(SCRIPT, encoding="utf-8")
    assert runner.invoke(app, ["new", str(d), "--script", str(src), "--title", "The Fall"]).exit_code == 0
    assert runner.invoke(app, ["board", "-p", str(d)]).exit_code == 0
    return d


@pytest.fixture
def ready(boarded):
    assert runner.invoke(app, ["cast", "--no-voices", "--count", "1", "-p", str(boarded)]).exit_code == 0
    p = StoryProject.load(boarded)
    for cid, e in p.cast().items():
        if e.kind != "voice":
            assert runner.invoke(app, ["approve", "sheet", cid, "s001", "-p", str(boarded)]).exit_code == 0
    return boarded


def image_beats(p):
    return [b for b in p.storyboard().beats if b.kind == "image"]


def test_images_all(ready):
    r = runner.invoke(app, ["images", "-p", str(ready)])
    assert r.exit_code == 0, r.output
    p = StoryProject.load(ready)
    assert all(b.image == "i001" for b in image_beats(p))
    again = runner.invoke(app, ["images", "-p", str(ready)])
    assert again.exit_code == 0 and "skipped" in again.output


def test_unapproved_cast_exit_2(boarded):
    r = runner.invoke(app, ["images", "-p", str(boarded)])
    assert r.exit_code == 2 and "no approved sheet" in r.output


def test_no_check(ready):
    r = runner.invoke(app, ["images", "--no-check", "-p", str(ready)])
    assert r.exit_code == 0, r.output
    p = StoryProject.load(ready)
    b = image_beats(p)[0]
    t = p.records(p.beat_images_dir(b.id), ImageTake)[0]
    assert t.verdict == "unchecked"


def test_fake_brain_fail_gives_second_take(ready, monkeypatch):
    p = StoryProject.load(ready)
    bid = image_beats(p)[0].id
    monkeypatch.setenv("FILMKIT_FAKE_BRAIN_FAIL", bid)
    r = runner.invoke(app, ["images", "--beat", bid, "-p", str(ready)])
    assert r.exit_code == 0, r.output
    assert [t.take_id for t in p.records(p.beat_images_dir(bid), ImageTake)] == ["i001", "i002"]


def test_reroll_and_pick(ready):
    p = StoryProject.load(ready)
    bid = image_beats(p)[0].id
    assert runner.invoke(app, ["images", "-p", str(ready)]).exit_code == 0
    assert runner.invoke(app, ["reroll", bid, "-p", str(ready)]).exit_code == 2
    r = runner.invoke(app, ["reroll", bid, "--image", "-p", str(ready)])
    assert r.exit_code == 0, r.output
    assert next(b for b in StoryProject.load(ready).storyboard().beats if b.id == bid).image == "i002"
    assert runner.invoke(app, ["pick", bid, "i001", "-p", str(ready)]).exit_code == 0
    assert next(b for b in StoryProject.load(ready).storyboard().beats if b.id == bid).image == "i001"
    assert runner.invoke(app, ["pick", bid, "i009", "-p", str(ready)]).exit_code == 2
    assert runner.invoke(app, ["pick", bid, "t001", "-p", str(ready)]).exit_code == 2
