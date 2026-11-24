import pytest
from typer.testing import CliRunner

from storykit.cli import app
from storykit.project import StoryProject
from storykit.publish.model import load_publish

runner = CliRunner()


@pytest.fixture
def drawn(voiced):
    assert runner.invoke(app, ["images", "-p", str(voiced)]).exit_code == 0
    return voiced


def test_publish_drafts_builds_and_prints(drawn):
    r = runner.invoke(app, ["publish", "-p", str(drawn)])
    assert r.exit_code == 0, r.output
    plan = load_publish(StoryProject.load(drawn))
    assert plan.title in r.output and "export/publish" in r.output
    assert (drawn / "export" / "publish" / "kit.md").is_file()
    again = runner.invoke(app, ["publish", "-p", str(drawn)])
    assert again.exit_code == 0 and not (drawn / "publish.prev.yaml").exists()
    redraft = runner.invoke(app, ["publish", "--redraft", "-p", str(drawn)])
    assert redraft.exit_code == 0 and (drawn / "publish.prev.yaml").is_file()


def test_redo_accept_and_bad_flags(drawn):
    assert runner.invoke(app, ["publish", "-p", str(drawn)]).exit_code == 0
    r = runner.invoke(app, ["publish", "--redo", "1", "--cover", "-p", str(drawn)])
    assert r.exit_code == 0, r.output
    assert load_publish(StoryProject.load(drawn)).thumbnails[0].cover_frame
    assert runner.invoke(app, ["publish", "--accept", "1", "-p", str(drawn)]).exit_code == 0
    assert runner.invoke(app, ["publish", "--redo", "1", "--accept", "1", "-p", str(drawn)]).exit_code == 2
    assert runner.invoke(app, ["publish", "--redo", "9", "-p", str(drawn)]).exit_code == 2
