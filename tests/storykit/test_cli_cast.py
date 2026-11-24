from __future__ import annotations

import pytest
from typer.testing import CliRunner

from filmkit.audio.voices import list_auditions_at, load_voice_at
from filmkit.backends import Problem
from filmkit.backends.fake import FakeBackend
from storykit import cli
from storykit.cli import app
from storykit.project import StoryProject

runner = CliRunner()

SCRIPT = "# The Fall\n\n## One\n\n[1452 — Hisarı]\n\nThe fortress rose. It cut the strait.\n\nOLD TOM: We stay.\n"


@pytest.fixture(autouse=True)
def fakes(monkeypatch):
    for v in ("FILMKIT_FAKE", "FILMKIT_FAKE_VOICE", "FILMKIT_FAKE_BRAIN"):
        monkeypatch.setenv(v, "1")


@pytest.fixture
def boarded(tmp_path):
    d = tmp_path / "s"
    src = tmp_path / "src.md"
    src.write_text(SCRIPT, encoding="utf-8")
    assert runner.invoke(app, ["new", str(d), "--script", str(src), "--title", "The Fall"]).exit_code == 0
    r = runner.invoke(app, ["board", "-p", str(d)])
    assert r.exit_code == 0, r.output
    return d


def test_cast_everything(boarded):
    r = runner.invoke(app, ["cast", "-p", str(boarded), "--count", "2"])
    assert r.exit_code == 0, r.output
    p = StoryProject.load(boarded)
    for cid, e in p.cast().items():
        if e.kind != "voice":
            assert len(list((p.cast_dir(cid) / "sheets").glob("s*.png"))) == 2, cid
    assert "acs story approve sheet" in r.output and "acs story approve voice" in r.output
    assert len(list_auditions_at(p.voice_dir("old_tom"))) == 2
    assert load_voice_at(p.voice_dir("narrator")).description
    assert not (p.cast_dir("narrator") / "sheets").exists()


def test_cast_ids_no_sheets(boarded):
    r = runner.invoke(app, ["cast", "narrator", "--no-sheets", "-p", str(boarded)])
    assert r.exit_code == 0, r.output
    p = StoryProject.load(boarded)
    assert len(list_auditions_at(p.voice_dir("narrator"))) == 4
    assert not (p.cast_dir("old_tom") / "sheets").exists()
    assert not (p.cast_dir("old_tom") / "voice").exists()


def test_approve_flow(boarded):
    assert runner.invoke(app, ["cast", "old_tom", "--count", "1", "-p", str(boarded)]).exit_code == 0
    r = runner.invoke(app, ["approve", "sheet", "old_tom", "s001", "-p", str(boarded)])
    assert r.exit_code == 0, r.output
    r = runner.invoke(app, ["approve", "voice", "old_tom", "a001", "-p", str(boarded)])
    assert r.exit_code == 0, r.output
    p = StoryProject.load(boarded)
    assert p.cast()["old_tom"].sheet == "s001"
    assert load_voice_at(p.voice_dir("old_tom")).approved == "a001"
    # nothing left to do for it now
    r = runner.invoke(app, ["cast", "old_tom", "--no-voices", "--no-sheets", "-p", str(boarded)])
    assert r.exit_code == 0


def test_approve_failed_audition_needs_force(boarded, monkeypatch):
    assert runner.invoke(app, ["cast", "old_tom", "--no-sheets", "--count", "1", "-p", str(boarded)]).exit_code == 0
    p = StoryProject.load(boarded)
    rec_path = p.voice_dir("old_tom") / "auditions" / "a001.json"
    rec_path.write_text(rec_path.read_text().replace('"verdict": "pass"', '"verdict": "fail"')
                        .replace('"reasons": []', '"reasons": ["buzz"]'))
    r = runner.invoke(app, ["approve", "voice", "old_tom", "a001", "-p", str(boarded)])
    assert r.exit_code == 2 and "--force" in r.output
    r = runner.invoke(app, ["approve", "voice", "old_tom", "a001", "--force", "-p", str(boarded)])
    assert r.exit_code == 0, r.output


def test_preflight_problem(boarded, monkeypatch):
    class Bad(FakeBackend):
        def check(self, templates):
            return [Problem("template missing"), Problem("model missing")]

    monkeypatch.setattr(cli, "make_image_backend", lambda project: Bad())
    r = runner.invoke(app, ["cast", "--no-voices", "-p", str(boarded)])
    assert r.exit_code == 2
    assert "template missing" in r.output and "model missing" in r.output
    p = StoryProject.load(boarded)
    assert not list((p.root / "cast").glob("*/sheets"))


def test_cast_needs_storyboard(tmp_path):
    d = tmp_path / "s"
    assert runner.invoke(app, ["new", str(d), "--topic", "x"]).exit_code == 0
    r = runner.invoke(app, ["cast", "-p", str(d)])
    assert r.exit_code == 2 and "acs story board" in r.output


def test_unknown_id(boarded):
    r = runner.invoke(app, ["cast", "nobody", "-p", str(boarded)])
    assert r.exit_code == 2 and "nobody" in r.output


def test_cast_warns_about_blank_descriptions(boarded):
    r = runner.invoke(app, ["cast", "--count", "1", "-p", str(boarded)])
    assert r.exit_code == 0, r.output
    assert ("old_tom: no description — sheets will be generic; add one in cast/old_tom/cast.yaml"
            in " ".join(r.output.split()))
    assert "narrator: no description" not in r.output
    p = StoryProject.load(boarded)
    path = p.cast_dir("old_tom") / "cast.yaml"
    path.write_text(path.read_text().replace("description: ''", "description: grey beard"))
    r = runner.invoke(app, ["cast", "--count", "1", "-p", str(boarded)])
    assert "no description" not in r.output


def _next_lines(d):
    r = runner.invoke(app, ["status", "-p", str(d)])
    assert r.exit_code == 0, r.output
    lines = r.output.splitlines()
    at = next(i for i, ln in enumerate(lines) if ln.startswith("next:"))
    return lines[at:]


def test_status_names_the_approve_command_for_what_waits(boarded):
    assert runner.invoke(app, ["cast", "--count", "1", "-p", str(boarded)]).exit_code == 0
    p = StoryProject.load(boarded)
    sheets = [cid for cid, e in p.cast().items() if (p.cast_dir(cid) / "sheets").is_dir()]
    voices = [cid for cid, e in p.cast().items() if e.kind != "place" and p.voice_dir(cid).is_dir()]
    assert sheets and voices
    both = _next_lines(boarded)
    assert both[0].startswith("next: acs story approve voice ") and " AUDITION -p " in both[0], both
    assert both[1].startswith("  and: acs story approve sheet ") and " TAKE -p " in both[1], both
    for cid in sheets:
        assert runner.invoke(app, ["approve", "sheet", cid, "s001", "-p", str(boarded)]).exit_code == 0
    only = _next_lines(boarded)
    want = f"acs story approve voice {voices[0]} AUDITION" if len(voices) == 1 else "acs story approve voice ID AUDITION"
    assert only[0].startswith(f"next: {want} -p ") and len(only) == 1, only


def test_status_names_approve_sheet_when_only_sheets_wait(boarded):
    assert runner.invoke(app, ["cast", "--count", "1", "-p", str(boarded)]).exit_code == 0
    p = StoryProject.load(boarded)
    for cid, e in p.cast().items():
        if e.kind != "place" and p.voice_dir(cid).is_dir():
            assert runner.invoke(app, ["approve", "voice", cid, "a001", "-p", str(boarded)]).exit_code == 0
    sheets = [cid for cid in p.cast() if (p.cast_dir(cid) / "sheets").is_dir()]
    want = f"acs story approve sheet {sheets[0]} TAKE" if len(sheets) == 1 else "acs story approve sheet ID TAKE"
    lines = _next_lines(boarded)
    assert lines[0].startswith(f"next: {want} -p ") and len(lines) == 1, lines
