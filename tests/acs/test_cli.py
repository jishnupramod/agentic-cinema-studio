import sys
import tomllib
from pathlib import Path

from typer.testing import CliRunner

from acs.cli import app
from storykit.cli import app as story_app

runner = CliRunner()
ROOT = Path(__file__).resolve().parents[2]


def test_acs_help_describes_product():
    r = runner.invoke(app, ["--help"])
    assert r.exit_code == 0
    for word in ("Agentic Cinema Studio", "story", "film", "setup", "doctor"):
        assert word in r.output


def test_acs_story_is_storykit():
    a = runner.invoke(app, ["story", "new", "--help"], prog_name="acs")
    b = runner.invoke(story_app, ["new", "--help"], prog_name="storykit")
    assert a.exit_code == 0 and b.exit_code == 0
    def norm(text, name):
        return " ".join(text.replace(name, "X").replace("│", " ").replace("╭", " ").replace("╮", " ")
                        .replace("╰", " ").replace("╯", " ").replace("─", " ").split())
    assert norm(a.output, "acs story") == norm(b.output, "storykit")


def test_acs_film_new_is_init(tmp_path):
    r = runner.invoke(app, ["film", "new", str(tmp_path / "f"), "--title", "X"])
    assert r.exit_code == 0, r.output
    assert (tmp_path / "f" / "film.yaml").is_file()


def test_acs_setup_and_doctor_register_on_both_apps():
    from filmkit.cli import app as film_app
    assert runner.invoke(app, ["setup", "--help"]).exit_code == 0
    assert runner.invoke(film_app, ["setup", "--help"]).exit_code == 0
    assert runner.invoke(app, ["doctor", "--help"]).exit_code == 0


def test_acs_no_args_starts_studio(monkeypatch, tmp_path):
    import studio.cli as studio_cli
    calls = []
    monkeypatch.setattr(studio_cli, "start_studio", lambda *a: calls.append(a))
    r = runner.invoke(app, ["--root", str(tmp_path), "--port", "9000", "--no-open"])
    assert r.exit_code == 0, r.output
    assert calls == [(tmp_path, 9000, True)]


def test_old_entry_points_still_declared():
    scripts = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["scripts"]
    assert {"acs", "filmkit", "storykit", "studio"} <= set(scripts)


def test_jobs_spawn_acs(tmp_path):
    from studio.jobs import build_job
    from tests.studio.test_jobs import projects
    (tmp_path / "films").mkdir()
    (tmp_path / "stories").mkdir()
    projects(tmp_path)
    j = build_job(tmp_path, "story.image", "story", "fall", {"beat": "b002"})
    assert j.argv[1:5] == ["-m", "acs", "story", "reroll"]
    j = build_job(tmp_path, "film.keyframe", "film", "cottage", {"shot": "s01_sh02"})
    assert j.argv[1:5] == ["-m", "acs", "film", "keyframes"]
