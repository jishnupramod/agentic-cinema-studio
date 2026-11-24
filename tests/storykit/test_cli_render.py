from typer.testing import CliRunner

from storykit.cli import app

from .test_encode import fake_story  # noqa: F401

runner = CliRunner()


def test_cli_render_preview(fake_story):  # noqa: F811
    p = fake_story()
    r = runner.invoke(app, ["render", "--preview", "-p", str(p.root)])
    assert r.exit_code == 0, r.output
    assert "preview.mp4" in r.output and "frames" in r.output
    assert (p.export_dir / "preview.mp4").is_file()


def test_cli_render_full(fake_story):  # noqa: F811
    p = fake_story()
    r = runner.invoke(app, ["render", "-p", str(p.root)])
    assert r.exit_code == 0, r.output
    assert "story.mp4" in r.output and "captions.srt" in r.output


def test_cli_render_missing_picks(fake_story):  # noqa: F811
    p = fake_story(picks=False)
    r = runner.invoke(app, ["render", "-p", str(p.root)])
    assert r.exit_code == 2 and "b002" in r.output
    assert runner.invoke(app, ["render", "--preview", "-p", str(p.root)]).exit_code == 0


def test_cli_render_warns_music_missing(fake_story):  # noqa: F811
    p = fake_story()
    r = runner.invoke(app, ["render", "--preview", "-p", str(p.root)])
    assert r.exit_code == 0, r.output
    assert "no music (or stale) for c01" in r.output and "acs story music" in r.output


def test_cli_render_prints_sound_note(fake_story):  # noqa: F811
    p = fake_story()
    r = runner.invoke(app, ["render", "--preview", "-p", str(p.root)])
    assert r.exit_code == 0, r.output
    assert "acs story sound" in " ".join(r.output.split())
