from typer.testing import CliRunner

from storykit.cli import app
from storykit.script import parse_script

runner = CliRunner()


def make(tmp_path):
    d = tmp_path / "s"
    r = runner.invoke(app, ["new", str(d), "--topic", "The fall", "--title", "The Fall", "--minutes", "2"])
    assert r.exit_code == 0, r.output
    return d


def test_write_fake(tmp_path, monkeypatch):
    monkeypatch.setenv("FILMKIT_FAKE_BRAIN", "1")
    d = make(tmp_path)
    r = runner.invoke(app, ["write", "-p", str(d)])
    assert r.exit_code == 0, r.output
    assert "target 300" in r.output and "2 chapters" in r.output and "2 sources" in r.output
    assert "acs story board" in r.output
    assert parse_script((d / "script.md").read_text()).speech_words() > 0
    assert (d / "sources.md").is_file()


def test_write_refuses_existing_then_force(tmp_path, monkeypatch):
    monkeypatch.setenv("FILMKIT_FAKE_BRAIN", "1")
    d = make(tmp_path)
    assert runner.invoke(app, ["write", "-p", str(d)]).exit_code == 0
    r = runner.invoke(app, ["write", "-p", str(d)])
    assert r.exit_code == 2 and "--force" in r.output
    assert runner.invoke(app, ["write", "-p", str(d), "--force"]).exit_code == 0
    assert (d / "script.prev.md").is_file()
