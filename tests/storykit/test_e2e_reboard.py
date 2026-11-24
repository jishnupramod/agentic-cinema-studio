"""The four kinds of script edit through the CLI with the fakes: only what changed is made again."""
from typer.testing import CliRunner

from storykit.cli import app
from storykit.project import StoryProject

SCRIPT = ("# The Fall\n\n## One\n\nThe fortress rose. It cut the strait.\n\n"
          "## Two\n\nThe river ran red. The siege ended.\n\n"
          "## Three\n\nA new city grew. Its markets filled.\n\n"
          "## Four\n\nThe harbour slept. Boats rested.\n")


def run(*args):
    r = CliRunner().invoke(app, list(args))
    assert r.exit_code == 0, (args, r.output)
    return r.output


def made(tmp_path, monkeypatch):
    for v in ("FILMKIT_FAKE", "FILMKIT_FAKE_VOICE", "FILMKIT_FAKE_BRAIN"):
        monkeypatch.setenv(v, "1")
    d, src = tmp_path / "s", tmp_path / "src.md"
    src.write_text(SCRIPT)
    run("new", str(d), "--script", str(src), "--title", "The Fall", "--no-music", "--no-sound")
    run("board", "-p", str(d))
    run("cast", "--no-sheets", "--count", "1", "-p", str(d))
    run("approve", "voice", "narrator", "a001", "-p", str(d))
    run("voice", "-p", str(d))
    run("images", "-p", str(d))
    return d


def files(d, suffix):
    """Files by identity (inode, mtime): carried-over ones are hard links and keep both, made ones are new."""
    return {(p.stat().st_ino, p.stat().st_mtime_ns) for p in (d / "beats").rglob(f"*{suffix}")}


def test_four_kinds_of_edit_make_only_what_changed(tmp_path, monkeypatch):
    d = made(tmp_path, monkeypatch)
    text = (d / "script.md").read_text()
    text = text.replace("The siege ended.", "The long siege ended.")                     # wording fix
    text = text.replace("Its markets filled.", "Its markets filled. Ships came.")        # added sentence
    text = text.replace("It cut the strait.", "")                                         # removed sentence
    one, rest = text.split("## Two")
    two, three = rest.split("## Three")
    (d / "script.md").write_text(one.split("## One")[0] + "## Three" + three.rstrip("\n") + "\n\n## Two" + two
                                 + "## One" + one.split("## One")[1])               # moved sections
    pngs, wavs = files(d, ".png"), files(d, ".wav")
    out = run("board", "-p", str(d))
    assert "reused 2 of 5 chapters; kept 4 of 4 pictures and 1 of 4 lines; 0 pictures and 3" in out.replace("\n", " ")
    status = run("status", "-p", str(d))
    assert "script.md changed" not in status
    run("voice", "-p", str(d))
    run("images", "-p", str(d))
    p = StoryProject.load(d)
    board = p.storyboard()
    assert all(b.image for b in board.beats if b.kind == "image")
    assert all(ln.take for b in board.beats for ln in b.lines)
    assert files(d, ".png") == pngs                   # no picture made again
    after = files(d, ".wav")
    assert len(wavs - after) == 3 and len(after - wavs) == 3   # three changed lines re-voiced, chapter Four's kept
    run("render", "-p", str(d))
