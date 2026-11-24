from typer.testing import CliRunner

from storykit.cli import app
from storykit.project import StoryProject

runner = CliRunner()


def test_new_topic(tmp_path):
    d = tmp_path / "the-fall"
    r = runner.invoke(app, ["new", str(d), "--topic", "the fall of rome"])
    assert r.exit_code == 0, r.output
    assert "acs story write" in r.output
    p = StoryProject.load(d)
    assert p.story.title == "the fall of rome" and p.story.aspect == "16:9" and p.story.minutes == 5
    assert (d / "brief.md").read_text().strip() == "the fall of rome"
    assert not (d / "script.md").exists()
    for sub in ("cast", "beats", "export"):
        assert (d / sub).is_dir()


def test_new_script(tmp_path):
    src = tmp_path / "my.md"
    src.write_text("Once upon a time.\n")
    d = tmp_path / "s"
    r = runner.invoke(app, ["new", str(d), "--script", str(src), "--title", "Custom", "--aspect", "9:16",
                            "--minutes", "2", "--style", "ink wash"])
    assert r.exit_code == 0, r.output
    assert "acs story board" in r.output
    assert (d / "script.md").read_text() == "Once upon a time.\n"
    s = StoryProject.load(d).story
    assert (s.title, s.aspect, s.minutes, s.style) == ("Custom", "9:16", 2, "ink wash")


def test_new_needs_exactly_one(tmp_path):
    src = tmp_path / "a.md"
    src.write_text("x")
    assert runner.invoke(app, ["new", str(tmp_path / "a")]).exit_code == 2
    r = runner.invoke(app, ["new", str(tmp_path / "b"), "--topic", "t", "--script", str(src)])
    assert r.exit_code == 2


def test_new_refuses_nonempty(tmp_path):
    d = tmp_path / "x"
    d.mkdir()
    (d / "f").write_text("1")
    assert runner.invoke(app, ["new", str(d), "--topic", "t"]).exit_code == 2


def test_new_bad_aspect(tmp_path):
    assert runner.invoke(app, ["new", str(tmp_path / "x"), "--topic", "t", "--aspect", "4:3"]).exit_code == 2


def test_new_missing_script(tmp_path):
    assert runner.invoke(app, ["new", str(tmp_path / "x"), "--script", str(tmp_path / "no.md")]).exit_code == 2


def test_new_without_music_and_sound(tmp_path):
    d = tmp_path / "quiet"
    r = runner.invoke(app, ["new", str(d), "--topic", "t", "--no-music", "--no-sound"])
    assert r.exit_code == 0, r.output
    s = StoryProject.load(d).story
    assert s.music.enabled is False and s.sound.enabled is False


def test_new_story_from_text(tmp_path):
    from storykit.scaffold import new_story
    root = new_story(tmp_path / "t", title="T", topic=None, script=None, script_text="Héllo\r\nworld\n",
                     aspect="9:16", minutes=1.5, style="")
    assert (root / "script.md").read_bytes() == "Héllo\r\nworld\n".encode("utf-8")
    assert StoryProject.load(root).story.music.enabled is True


def test_new_story_needs_exactly_one_source(tmp_path):
    import pytest
    from storykit.project import StoryError
    from storykit.scaffold import new_story
    with pytest.raises(StoryError, match="exactly one"):
        new_story(tmp_path / "x", title="X", topic="t", script=None, script_text="s", aspect="16:9", minutes=1,
                  style="")
