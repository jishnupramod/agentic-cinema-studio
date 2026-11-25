from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from PIL import Image

from storykit.project import StoryProject


def png(path: Path, size=(64, 36), color=(120, 90, 60)) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, color).save(path)
    return path


@pytest.fixture
def make_story(tmp_path):
    def make(name: str = "story", script: str | None = None, **story_fields) -> StoryProject:
        root = tmp_path / name
        root.mkdir(parents=True, exist_ok=True)
        fields = {"title": "Test Story", **story_fields}
        (root / "story.yaml").write_text(yaml.safe_dump(fields, sort_keys=False), encoding="utf-8")
        if script is not None:
            (root / "script.md").write_text(script, encoding="utf-8")
        return StoryProject.load(root)

    return make


TWO_CHAPTERS = ("# The Fall\n\n## One\n\nThe fortress rose. It cut the strait.\n\n"
                "## Two\n\nThe river ran red. The siege ended.\n")
FAST_MUSIC = {"min_gen_s": 4, "margin_s": 9, "candidates": 1}  # the fake backend ends with 8 s of silence


def set_story_fields(root: Path, **fields) -> None:
    cfg = yaml.safe_load((root / "story.yaml").read_text(encoding="utf-8"))
    cfg.update(fields)
    (root / "story.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")


@pytest.fixture
def boarded2(tmp_path, monkeypatch):
    """A two-chapter story, boarded, with every fake switch on and a cheap music config."""
    from typer.testing import CliRunner
    from storykit.cli import app
    for v in ("FILMKIT_FAKE", "FILMKIT_FAKE_VOICE", "FILMKIT_FAKE_BRAIN"):
        monkeypatch.setenv(v, "1")
    monkeypatch.delenv("FILMKIT_FAKE_BRAIN_FAIL", raising=False)
    d, src = tmp_path / "s", tmp_path / "src.md"
    src.write_text(TWO_CHAPTERS, encoding="utf-8")
    runner = CliRunner()
    for args in (["new", str(d), "--script", str(src), "--title", "The Fall"], ["board", "-p", str(d)]):
        assert runner.invoke(app, args).exit_code == 0
    set_story_fields(d, music=dict(FAST_MUSIC))
    return d


@pytest.fixture
def voiced(boarded2):
    from typer.testing import CliRunner
    from storykit.cli import app
    runner = CliRunner()
    d = boarded2

    def run(*args):
        r = runner.invoke(app, list(args))
        assert r.exit_code == 0, r.output

    run("cast", "--no-sheets", "--count", "1", "-p", str(d))
    p = StoryProject.load(d)
    for cid, e in p.cast().items():
        if e.kind != "place" and p.voice_dir(cid).is_dir():
            run("approve", "voice", cid, "a001", "-p", str(d))
    run("voice", "-p", str(d))
    return d


def assert_golden(actual: str, expected: str) -> None:
    """Exact-pixel goldens were rendered on macOS; other platforms' Pillow builds rasterise text slightly
    differently. Everything before this line still runs everywhere; only the hash comparison is macOS-only."""
    import sys

    import pytest
    if sys.platform != "darwin":
        pytest.skip("pixel goldens are recorded on macOS")
    assert actual == expected
