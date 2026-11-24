from pathlib import Path

import pytest
from typer.testing import CliRunner

from acs.cli import app
from filmkit import settings as S

runner = CliRunner()


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("HOME", str(h))
    for n in ("ACS_CONFIG_DIR", "FILMKIT_CONFIG_DIR", "STORYKIT_CONFIG_DIR"):
        monkeypatch.delenv(n, raising=False)
    return h


def test_root_explicit_wins(home, tmp_path):
    assert S.resolve_root(tmp_path / "x", home, S.MachineSettings()) == tmp_path / "x"


def test_root_cwd_with_stories_wins(home, tmp_path):
    cwd = tmp_path / "work"
    (cwd / "stories").mkdir(parents=True)
    assert S.resolve_root(None, cwd, S.MachineSettings()) == cwd


def test_root_defaults_to_projects_folder(home):
    root = S.resolve_root(None, home, S.MachineSettings())
    assert root == home / "Movies" / "Agentic Cinema Studio"
    assert (root / "stories").is_dir() and (root / "films").is_dir()


def test_root_uses_saved_projects_folder(home, tmp_path):
    p = tmp_path / "mine"
    root = S.resolve_root(None, home, S.MachineSettings(projects_dir=str(p)))
    assert root == p and (p / "films").is_dir()


def test_place_new_bare_name(home, tmp_path):
    s = S.MachineSettings()
    assert S.place_new(Path("moon"), "story", home, s) == home / "Movies" / "Agentic Cinema Studio" / "stories" / "moon"
    cwd = tmp_path / "work"
    (cwd / "stories").mkdir(parents=True)
    assert S.place_new(Path("moon"), "story", cwd, s) == cwd / "stories" / "moon"
    assert S.place_new("moon", "film", cwd, s) == cwd / "films" / "moon"


def test_place_new_path_used_as_given(home):
    s = S.MachineSettings()
    assert S.place_new("./moon", "story", home, s) == (home / "moon").resolve()
    assert S.place_new("/abs/moon", "story", home, s) == Path("/abs/moon")
    assert S.place_new("a/b", "film", home, s) == (home / "a" / "b").resolve()


def test_story_new_prints_where(home, monkeypatch):
    monkeypatch.chdir(home)
    r = runner.invoke(app, ["story", "new", "moon", "--topic", "T"])
    assert r.exit_code == 0, r.output
    where = home / "Movies" / "Agentic Cinema Studio" / "stories" / "moon"
    assert "created" + "".join(str(where).split()) in "".join(r.output.split())
    assert where.is_dir()


def test_film_new_places_bare_name(home, monkeypatch):
    monkeypatch.chdir(home)
    r = runner.invoke(app, ["film", "new", "reel"])
    assert r.exit_code == 0, r.output
    assert (home / "Movies" / "Agentic Cinema Studio" / "films" / "reel").is_dir()


def test_studio_alias_keeps_dot_default(home, tmp_path, monkeypatch):
    from studio import cli as sc
    work = tmp_path / "work"
    (work / "films").mkdir(parents=True)
    static = tmp_path / "static"
    static.mkdir()
    (static / "index.html").write_text("x")
    seen = {}
    monkeypatch.setattr(sc, "STATIC_DIR", static)
    monkeypatch.setattr(sc, "create_app", lambda root, *a, **k: seen.setdefault("root", root))
    monkeypatch.setattr(sc, "serve", lambda *a, **k: None)
    monkeypatch.setattr(sc.webbrowser, "open", lambda *a: None)
    monkeypatch.chdir(work)
    r = runner.invoke(sc.app, ["--no-open"])
    assert r.exit_code == 0, r.output
    assert seen["root"] == work.resolve()


def test_setup_folders_save(home, tmp_path):
    p = tmp_path / "proj"
    r = runner.invoke(app, ["setup", "projects-folder", str(p)])
    assert r.exit_code == 0, r.output
    assert S.load_settings()[0].projects_dir == str(p)
    assert (p / "stories").is_dir() and (p / "films").is_dir()
    m = tmp_path / "models"
    bad = runner.invoke(app, ["setup", "models-folder", str(m)])
    assert bad.exit_code == 1
    m.mkdir()
    ok = runner.invoke(app, ["setup", "models-folder", str(m)])
    assert ok.exit_code == 0, ok.output
    assert S.load_settings()[0].models_dir == str(m)
    assert S.load_settings()[0].projects_dir == str(p)


def test_projects_folder_if_unset_keeps_the_saved_one(home, tmp_path):
    first, second = tmp_path / "first", tmp_path / "second"
    r = runner.invoke(app, ["setup", "projects-folder", "--if-unset", str(first)])
    assert r.exit_code == 0, r.output
    assert S.load_settings()[0].projects_dir == str(first)
    r = runner.invoke(app, ["setup", "projects-folder", "--if-unset", str(second)])
    assert r.exit_code == 0, r.output
    assert S.load_settings()[0].projects_dir == str(first)
    assert not second.exists()
