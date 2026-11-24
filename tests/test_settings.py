import pytest

from filmkit.settings import MachineSettings, config_dir, load_settings, save_settings, settings_path


def test_config_dir_follows_the_env(tmp_path, monkeypatch):
    monkeypatch.delenv("ACS_CONFIG_DIR")
    monkeypatch.setenv("FILMKIT_CONFIG_DIR", str(tmp_path / "cfg"))
    assert config_dir() == tmp_path / "cfg"
    assert settings_path() == tmp_path / "cfg" / "settings.yaml"


def test_config_dir_default(monkeypatch):
    from pathlib import Path
    monkeypatch.delenv("FILMKIT_CONFIG_DIR", raising=False)
    monkeypatch.delenv("ACS_CONFIG_DIR", raising=False)
    assert config_dir() == Path.home() / ".config" / "acs"


def test_missing_file_gives_defaults(tmp_path, monkeypatch):
    monkeypatch.setenv("ACS_CONFIG_DIR", str(tmp_path / "none"))
    s, problem = load_settings()
    assert s.models_dir is None and problem is None
    assert not (tmp_path / "none").exists()          # reading creates nothing


def test_round_trip(tmp_path, monkeypatch):
    monkeypatch.setenv("ACS_CONFIG_DIR", str(tmp_path / "cfg"))
    save_settings(MachineSettings(models_dir=str(tmp_path)))
    s, problem = load_settings()
    assert s.models_dir == str(tmp_path) and problem is None


@pytest.mark.parametrize("text", ["models_dir: [1, 2]\n", "nope: 1\n", ": : :\n", "- a list\n"])
def test_broken_file_gives_defaults_and_a_problem(tmp_path, monkeypatch, text):
    monkeypatch.setenv("ACS_CONFIG_DIR", str(tmp_path))
    (tmp_path / "settings.yaml").write_text(text)
    s, problem = load_settings()
    assert s.models_dir is None
    assert problem and str(tmp_path / "settings.yaml") in problem


def test_non_utf8_file_gives_defaults_and_a_problem(tmp_path, monkeypatch):
    monkeypatch.setenv("ACS_CONFIG_DIR", str(tmp_path))
    (tmp_path / "settings.yaml").write_bytes(b"\xff\xfe\x00bad")
    s, problem = load_settings()
    assert s.models_dir is None and "settings.yaml" in problem


def test_config_dir_acs_env(monkeypatch, tmp_path):
    from filmkit import settings
    for n in ("ACS_CONFIG_DIR", "FILMKIT_CONFIG_DIR", "STORYKIT_CONFIG_DIR"):
        monkeypatch.delenv(n, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    assert settings.config_dir() == tmp_path / ".config" / "acs"
    monkeypatch.setenv("FILMKIT_CONFIG_DIR", "/y")
    assert str(settings.config_dir()) == "/y"
    monkeypatch.setenv("ACS_CONFIG_DIR", "/x")
    assert str(settings.config_dir()) == "/x"


def test_load_settings_reads_legacy_file(monkeypatch, tmp_path):
    from filmkit import settings
    for n in ("ACS_CONFIG_DIR", "FILMKIT_CONFIG_DIR", "STORYKIT_CONFIG_DIR"):
        monkeypatch.delenv(n, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    legacy = tmp_path / ".config" / "filmkit" / "settings.yaml"
    legacy.parent.mkdir(parents=True)
    legacy.write_text("models_dir: /m\n")
    assert settings.load_settings()[0].models_dir == "/m"
    settings.save_settings(settings.MachineSettings(models_dir="/n"))
    assert (tmp_path / ".config" / "acs" / "settings.yaml").exists()
    assert settings.load_settings()[0].models_dir == "/n"


def test_tests_never_use_an_inherited_config_dir(tmp_path_factory):
    """The conftest points every config-dir name at a temp folder, so a shell's ACS_CONFIG_DIR can't leak in."""
    import os
    from filmkit.settings import config_dir
    base = tmp_path_factory.getbasetemp()
    assert base in config_dir().parents
    assert "FILMKIT_CONFIG_DIR" not in os.environ and "STORYKIT_CONFIG_DIR" not in os.environ
