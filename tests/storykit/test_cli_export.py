from typer.testing import CliRunner

from storykit.cli import app
from storykit.models import Story

from .test_encode import fake_story  # noqa: F401

runner = CliRunner()


def test_cli_export(fake_story, monkeypatch):  # noqa: F811
    monkeypatch.setattr(Story, "output_size", lambda self: (72, 128))
    p = fake_story(music={"enabled": True})
    (p.root / "music.yaml").write_text(
        "cues:\n- id: c01\n  chapter: Part Two\n  tags: calm\n  bpm: 80\n  key: C major\n", encoding="utf-8")
    r = runner.invoke(app, ["export", "-p", str(p.root)])
    assert r.exit_code == 0, r.output
    assert "export/resolve" in r.output.replace("\n", "") and "timeline.fcpxml" in r.output
    assert "no music for c01" in r.output and "left off the music lane" in r.output
    assert (p.export_dir / "resolve" / "timeline.fcpxml").is_file()


def test_cli_export_missing_picks(fake_story):  # noqa: F811
    p = fake_story(picks=False)
    r = runner.invoke(app, ["export", "-p", str(p.root)])
    assert r.exit_code == 2 and "b002" in r.output


def _export(fake_story, monkeypatch):  # noqa: F811
    monkeypatch.setattr(Story, "output_size", lambda self: (72, 128))
    p = fake_story(music={"enabled": False})
    return p


def test_cli_export_without_a_sound_plan_says_so(fake_story, monkeypatch):  # noqa: F811
    p = _export(fake_story, monkeypatch)
    r = runner.invoke(app, ["export", "-p", str(p.root)])
    out = " ".join(r.output.split())
    assert r.exit_code == 0, r.output
    assert "no sound.yaml — run acs story sound" in out and "no sound for" not in out


def test_cli_export_with_a_broken_sound_plan_says_so(fake_story, monkeypatch):  # noqa: F811
    p = _export(fake_story, monkeypatch)
    (p.root / "sound.yaml").write_text("effects:\n  - id: e01\n    beat: b999\n    seconds: 2\n    prompt: x\n")
    r = runner.invoke(app, ["export", "-p", str(p.root)])
    out = " ".join(r.output.split())
    assert r.exit_code == 0, r.output
    assert "sound.yaml has problems — sound left off the export" in out and "no sound for" not in out
