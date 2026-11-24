import pytest
from typer.testing import CliRunner

from storykit.cli import app
from storykit.project import StoryProject

from .test_cli_images import boarded, fakes  # noqa: F401

runner = CliRunner()


def approve_all(d):
    assert runner.invoke(app, ["cast", "--count", "1", "-p", str(d)]).exit_code == 0
    p = StoryProject.load(d)
    for cid, e in p.cast().items():
        if e.kind != "voice":
            assert runner.invoke(app, ["approve", "sheet", cid, "s001", "-p", str(d)]).exit_code == 0
        if e.kind != "place":
            assert runner.invoke(app, ["approve", "voice", cid, "a001", "-p", str(d)]).exit_code == 0


def test_make_preview(boarded):  # noqa: F811
    approve_all(boarded)
    r = runner.invoke(app, ["make", "--preview", "-p", str(boarded)])
    assert r.exit_code == 0, r.output
    p = StoryProject.load(boarded)
    assert (p.export_dir / "preview.mp4").is_file()
    assert (p.export_dir / "contact_sheet.png").is_file()
    assert (p.export_dir / "report.md").is_file()


def test_make_stops_at_first_preflight(boarded):  # noqa: F811
    r = runner.invoke(app, ["make", "--preview", "-p", str(boarded)])
    assert r.exit_code == 2
    assert not (StoryProject.load(boarded).export_dir / "preview.mp4").exists()


def test_render_writes_sheet_and_report(boarded):  # noqa: F811
    approve_all(boarded)
    assert runner.invoke(app, ["voice", "-p", str(boarded)]).exit_code == 0
    assert runner.invoke(app, ["images", "-p", str(boarded)]).exit_code == 0
    assert runner.invoke(app, ["render", "--preview", "-p", str(boarded)]).exit_code == 0
    p = StoryProject.load(boarded)
    assert (p.export_dir / "contact_sheet.png").is_file() and (p.export_dir / "report.md").is_file()


def test_render_warns_about_stale_picks(boarded):  # noqa: F811
    approve_all(boarded)
    assert runner.invoke(app, ["voice", "-p", str(boarded)]).exit_code == 0
    assert runner.invoke(app, ["images", "-p", str(boarded)]).exit_code == 0
    r = runner.invoke(app, ["render", "--preview", "-p", str(boarded)])
    assert r.exit_code == 0 and "stale picks" not in r.output
    p = StoryProject.load(boarded)
    bid = next(b.id for b in p.storyboard().beats if b.kind == "image" and b.lines)
    p.update_beat(bid, lambda b: (setattr(b, "picture", "A new picture"),
                                  setattr(b.lines[0], "text", b.lines[0].text + " Again.")))
    r = runner.invoke(app, ["render", "--preview", "-p", str(boarded)])
    assert r.exit_code == 0, r.output
    out = " ".join(r.output.split())
    assert f"stale picks: {bid}, {bid} line 1" in out
    assert out.index("stale picks") < out.index("preview.mp4")
