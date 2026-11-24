"""`acs story status` names a picked take that failed its check as flagged, not as something blocking the story."""
from types import SimpleNamespace

from typer.testing import CliRunner

from storykit import cli, stages
from storykit.report import Status


def _status(**o) -> Status:
    base = dict(script_changed=False, cast_missing=[], lines_total=2, lines_picked=2, lines_needs_you=[],
                lines_stale=[], images_total=10, images_picked=10, images_needs_you=[], images_stale=[])
    return Status(**{**base, **o})


def _run(monkeypatch, tmp_path, st: Status, stage=None):
    monkeypatch.setattr(cli, "_load", lambda project: SimpleNamespace(story=SimpleNamespace(title="AI in film"),
                                                                      root=tmp_path))
    monkeypatch.setattr(cli, "story_status", lambda p: st)
    monkeypatch.setattr(stages, "next_step", lambda p: SimpleNamespace(stage=stage, command=None, needs_you=False,
                                                                       why=""))
    r = CliRunner().invoke(cli.app, ["status", "-p", str(tmp_path)])
    assert r.exit_code == 0, r.output
    return r.output


def test_flagged_picks_are_named_as_flagged(monkeypatch, tmp_path):
    out = _run(monkeypatch, tmp_path, _status(images_needs_you=["b009"], lines_needs_you=["b003 line 2"]))
    assert "images: 10/10 picked\n  flagged by the check: b009\n" in out
    assert "lines: 2/2 picked\n  flagged by the check: b003 line 2\n" in out
    assert "needs you" not in out
    assert "next: nothing — everything is done; look over the flagged picks first: b003 line 2, b009" in out


def test_done_without_flags(monkeypatch, tmp_path):
    out = _run(monkeypatch, tmp_path, _status())
    assert "next: nothing — everything is done\n" in out and "flagged" not in out


def test_music_and_sound_flags_too(monkeypatch, tmp_path):
    out = _run(monkeypatch, tmp_path, _status(music_enabled=True, music_total=1, music_picked=1,
                                              music_needs_you=["m1"]))
    assert "music: 1/1 picked\n  flagged by the check: m1\n" in out
    assert "look over the flagged picks first: m1" in out
