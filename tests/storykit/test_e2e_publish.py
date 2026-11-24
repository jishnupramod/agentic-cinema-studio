# tests/storykit/test_e2e_publish.py
"""A story from script to YouTube kit with the fakes: chapters line up with the render, sources and limits hold."""
from PIL import Image
from typer.testing import CliRunner

from storykit.cli import app
from storykit.project import StoryProject
from storykit.publish.text import chapters
from storykit.timeline import build_timeline

SCRIPT = ("# The Fall\n\n## One\n\nThe fortress rose. It cut the strait. The walls were thick and tall.\n\n"
          "## Two\n\nThe river ran red. The siege ended. A long quiet came.\n\n"
          "## Three\n\nA new city grew. Its markets filled. Ships came from far away.\n")


def run(*args):
    r = CliRunner().invoke(app, list(args))
    assert r.exit_code == 0, (args, r.output)
    return r.output


def test_script_to_kit(tmp_path, monkeypatch):
    for v in ("FILMKIT_FAKE", "FILMKIT_FAKE_VOICE", "FILMKIT_FAKE_BRAIN"):
        monkeypatch.setenv(v, "1")
    d, src = tmp_path / "s", tmp_path / "src.md"
    src.write_text(SCRIPT)
    run("new", str(d), "--script", str(src), "--title", "The Fall", "--no-music", "--no-sound")
    (d / "sources.md").write_text("# Sources — The Fall\n\n## One\n\n- A claim — [Atlas](https://example.org/a)\n")
    for args in (["board"], ["cast", "--no-sheets", "--count", "1"], ["approve", "voice", "narrator", "a001"],
                 ["voice"], ["images"], ["render"]):
        run(*args, "-p", str(d))
    out = run("publish", "-p", str(d))
    kit = d / "export" / "publish"
    description = (kit / "description.txt").read_text()
    p = StoryProject.load(d)
    expected = chapters(build_timeline(p))
    if expected.lines:
        assert "Chapters\n" + "\n".join(expected.lines) in description
    else:
        assert "Chapters" not in description and expected.why_not in (kit / "kit.md").read_text()
    assert "Atlas — https://example.org/a" in description
    assert len(description) <= 5000 and len((kit / "tags.txt").read_text().strip()) <= 500
    for name in ("thumbnail-1.jpg", "cover-1.jpg"):
        with Image.open(kit / name) as img:
            assert img.size == ((1280, 720) if name.startswith("thumbnail") else (1080, 1920))
        assert (kit / name).stat().st_size <= 2_000_000
    assert "export/publish" in out
