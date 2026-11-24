import yaml
from typer.testing import CliRunner

from filmkit.cli import app

runner = CliRunner()


def _env(monkeypatch):
    for k in ("FILMKIT_FAKE_SOUND", "FILMKIT_FAKE_BRAIN", "FILMKIT_FAKE_VOICE"):
        monkeypatch.setenv(k, "1")


def _videos(root):
    from .conftest import approve_videos
    approve_videos(root)


def test_plan_make_approve_reroll_preview_export(make_project, monkeypatch):
    _env(monkeypatch)
    root = make_project()
    _videos(root)
    r = runner.invoke(app, ["sound", "plan", "-p", str(root)])
    assert r.exit_code == 0, r.output
    assert "a01" in r.output and "e01" in r.output and "acs film sound make" in r.output
    r = runner.invoke(app, ["sound", "make", "-p", str(root)])
    assert r.exit_code == 0, r.output
    assert "picked" in r.output and "x001" in r.output   # the note column wraps in a narrow terminal
    r = runner.invoke(app, ["sound", "approve", "e01", "x002", "-p", str(root)])
    assert r.exit_code == 0 and "e01: approved x002" in r.output
    r = runner.invoke(app, ["sound", "reroll", "e01", "-p", str(root)])
    assert r.exit_code == 0 and "x003" in r.output
    r = runner.invoke(app, ["preview", "-p", str(root)])
    assert r.exit_code == 0 and (root / "export/preview.mp4").is_file()
    r = runner.invoke(app, ["export", "-p", str(root)])
    assert r.exit_code == 0 and "sound:" in r.output and (root / "export/sound/a01.wav").is_file()
    r = runner.invoke(app, ["status", "-p", str(root)])
    assert "sound: 3 cues ready" in r.output and "sound next: acs film preview" in r.output


def test_make_without_a_plan_and_with_a_broken_one(make_project, monkeypatch):
    _env(monkeypatch)
    root = make_project()
    r = runner.invoke(app, ["sound", "make", "-p", str(root)])
    assert r.exit_code == 2 and "no sound.yaml — run acs film sound plan" in r.output
    (root / "sound.yaml").write_text(yaml.safe_dump({"effects": [
        {"id": "e01", "shot": "gone", "seconds": 2, "prompt": "x"}]}))
    r = runner.invoke(app, ["sound", "make", "-p", str(root)])
    assert r.exit_code == 2 and "unknown shot gone" in r.output and "delete sound.yaml" in r.output
    r = runner.invoke(app, ["export", "-p", str(root)])
    assert r.exit_code == 0 and "sound.yaml has problems — sound left off the export" in r.output


def test_sound_off(make_project, monkeypatch):
    _env(monkeypatch)
    root = make_project()
    film = yaml.safe_load((root / "film.yaml").read_text())
    film["sound"] = {"enabled": False}
    (root / "film.yaml").write_text(yaml.safe_dump(film))
    for args in (["sound", "plan"], ["sound", "make"]):
        r = runner.invoke(app, [*args, "-p", str(root)])
        assert r.exit_code == 0 and "sound is off in film.yaml" in r.output


def test_missing_runtime_stops_make(make_project, monkeypatch, tmp_path):
    _env(monkeypatch)
    monkeypatch.delenv("FILMKIT_FAKE_SOUND")
    root = make_project()
    film = yaml.safe_load((root / "film.yaml").read_text())
    film["sound"] = {"runtime": str(tmp_path / "none")}
    (root / "film.yaml").write_text(yaml.safe_dump(film))
    (root / "sound.yaml").write_text(yaml.safe_dump({"effects": [
        {"id": "e01", "shot": "s01_sh01", "seconds": 2, "prompt": "x"}]}))
    r = runner.invoke(app, ["sound", "make", "-p", str(root)])
    assert r.exit_code == 2 and "no Stable Audio runtime" in r.output and "film.yaml" in r.output


def test_make_table_shows_the_pick_and_the_reroll_hint(make_project, monkeypatch):
    from filmkit.audio.backend import FakeVoiceBackend
    _env(monkeypatch)
    monkeypatch.setattr(FakeVoiceBackend, "transcribe", lambda self, wav, language=None: "hello there my friend")
    root = make_project()
    _videos(root)
    assert runner.invoke(app, ["sound", "plan", "-p", str(root)]).exit_code == 0
    r = runner.invoke(app, ["sound", "make", "-p", str(root)])
    assert r.exit_code == 0, r.output
    flat = " ".join(r.output.split())
    assert "picked" in r.output.split("\n")[1]
    assert "acs film sound reroll e01 -p" in flat and "acs film sound approve e01 x001" in flat
    assert "next: acs film preview" in flat
