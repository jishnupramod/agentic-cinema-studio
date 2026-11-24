import yaml
from typer.testing import CliRunner

from storykit.cli import _fail, app
from storykit.project import StoryProject

runner = CliRunner()

SCRIPT = "# The Fall\n\n## One\n\n[1452 — Hisarı]\n\nThe fortress rose. It cut the strait.\n\nOLD TOM: We stay.\n"


def make(tmp_path, script):
    d = tmp_path / "s"
    src = tmp_path / "src.md"
    src.write_text(script, encoding="utf-8")
    r = runner.invoke(app, ["new", str(d), "--script", str(src), "--title", "The Fall"])
    assert r.exit_code == 0, r.output
    return d


def test_board_fake_end_to_end(tmp_path, monkeypatch):
    monkeypatch.setenv("FILMKIT_FAKE_BRAIN", "1")
    d = make(tmp_path, SCRIPT)
    r = runner.invoke(app, ["board", "-p", str(d)])
    assert r.exit_code == 0, r.output
    assert "acs story cast" in r.output
    assert "old_tom" in r.output
    p = StoryProject.load(d)
    board = p.storyboard()
    assert [b.kind for b in board.beats] == ["card", "card", "image"]
    assert "old_tom" in p.cast() and "narrator" in p.cast()
    assert yaml.safe_load((d / "storyboard.yaml").read_text())["script_hash"]


def test_board_pace_and_force_flags(tmp_path, monkeypatch):
    monkeypatch.setenv("FILMKIT_FAKE_BRAIN", "1")
    d = make(tmp_path, SCRIPT)
    assert runner.invoke(app, ["board", "-p", str(d), "--pace", "dense"]).exit_code == 0
    assert runner.invoke(app, ["board", "-p", str(d), "--force"]).exit_code == 0


def test_board_script_problem_exit_2(tmp_path, monkeypatch):
    monkeypatch.setenv("FILMKIT_FAKE_BRAIN", "1")
    d = make(tmp_path, "Hello.\n\n[1452]\n")
    r = runner.invoke(app, ["board", "-p", str(d)])
    assert r.exit_code == 2
    assert "line 3" in r.output and "[1452]" in r.output


def test_board_again_is_up_to_date_and_fresh_redraws(tmp_path, monkeypatch):
    for v in ("FILMKIT_FAKE", "FILMKIT_FAKE_VOICE", "FILMKIT_FAKE_BRAIN"):
        monkeypatch.setenv(v, "1")
    d, src = tmp_path / "s", tmp_path / "src.md"
    src.write_text("# T\n\nOne. Two.\n")
    runner = CliRunner()
    assert runner.invoke(app, ["new", str(d), "--script", str(src), "--title", "T"]).exit_code == 0
    assert runner.invoke(app, ["board", "-p", str(d)]).exit_code == 0
    (d / "beats" / "b001" / "images").mkdir(parents=True)
    r = runner.invoke(app, ["board", "-p", str(d)])
    assert r.exit_code == 0 and "the storyboard is up to date" in r.output
    (d / "script.md").write_text("# T\n\nOne. Two. Three.\n")
    r = runner.invoke(app, ["board", "-p", str(d)])
    assert r.exit_code == 0 and "reused 0 of 1 chapters" in r.output
    for flag in ("--fresh", "--force"):
        r = runner.invoke(app, ["board", flag, "-p", str(d)])
        assert r.exit_code == 0, r.output
    assert len(list(d.glob("beats.prev-*"))) >= 2


def test_fail_prints_brackets_intact(capsys):
    import typer
    try:
        _fail("the overlay [1452] must be [red]followed[/red]")
    except typer.Exit:
        pass
    out = capsys.readouterr().out
    assert "[1452]" in out and "[red]followed[/red]" in out
