"""Sound is skipped, never failed, while Stable Audio isn't ready (not installed, not signed in, licence not
accepted): a first story still finishes with narration and music. Once it is ready, sound fails as it always did."""
from pathlib import Path

import pytest
import yaml
from typer.testing import CliRunner

from filmkit import hf
from filmkit.audio.sfx import FakeSoundBackend, SoundBackendDown
from storykit.cli import app
from storykit.project import StoryError, StoryProject
from storykit.stages import next_step, stages

from .conftest import FAST_MUSIC, set_story_fields

runner = CliRunner()
REASON = hf.NOT_SIGNED_IN
SKIPPED = "Skipped: sign in to Hugging Face on Setup to add sound."


def by_id(p):
    return {s.id: s for s in stages(p)}


@pytest.fixture
def not_ready(monkeypatch):
    seen = []

    def reason(runtime):
        seen.append(runtime)
        return REASON
    monkeypatch.setattr(hf, "sound_ready", reason)
    return seen


def test_story_sound_stage_skips_when_not_ready(voiced, not_ready):
    d = voiced
    set_story_fields(d, music={"enabled": False})
    s = by_id(StoryProject.load(d))["sound"]
    assert s.state == "off" and s.command is None and s.skipped is True
    assert s.detail == SKIPPED
    assert not_ready == ["~/stable-audio-3"]
    nxt = next_step(StoryProject.load(d))
    assert nxt.stage in ("images", "render") and nxt.command != "acs story sound"


def test_story_sound_stage_ready_when_ready(voiced):
    d = voiced
    set_story_fields(d, music={"enabled": False})
    s = by_id(StoryProject.load(d))["sound"]
    assert s.state == "ready" and s.command == "acs story sound" and s.skipped is False


def test_sound_off_stays_off_without_asking(voiced, not_ready):
    set_story_fields(voiced, music={"enabled": False}, sound={"enabled": False})
    off = by_id(StoryProject.load(voiced))["sound"]
    assert off.detail == "sound is off" and off.skipped is False
    assert not_ready == []


def _fast_story(tmp_path: Path) -> str:
    d = str(tmp_path / "auto")
    src = tmp_path / "src.md"
    src.write_text("# The Fall\n\n## One\n\nThe fortress rose. It cut the strait.\n", encoding="utf-8")
    r = runner.invoke(app, ["new", d, "--script", str(src), "--title", "The Fall"])
    assert r.exit_code == 0, r.output
    cfg = yaml.safe_load(open(f"{d}/story.yaml", encoding="utf-8"))
    cfg["timing"] = {"title_s": 0.5, "chapter_s": 0.5, "min_beat_s": 0.5, "crossfade_s": 0.1,
                     "overlay_s": 0.5, "lead_s": 0.1, "gap_s": 0.1, "tail_s": 0.1}
    cfg["music"] = dict(FAST_MUSIC)
    Path(f"{d}/story.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")
    return d


def test_auto_finishes_without_sound(tmp_path, not_ready, monkeypatch):
    for v in ("FILMKIT_FAKE", "FILMKIT_FAKE_VOICE", "FILMKIT_FAKE_BRAIN"):
        monkeypatch.setenv(v, "1")
    monkeypatch.delenv("FILMKIT_FAKE_BRAIN_FAIL", raising=False)
    d = _fast_story(tmp_path)
    r = runner.invoke(app, ["auto", d])
    assert r.exit_code == 0, r.output
    p = StoryProject.load(d)
    assert (p.export_dir / "story.mp4").is_file()
    assert not (p.root / "sound.yaml").exists()
    decisions = (p.export_dir / "decisions.md").read_text(encoding="utf-8")
    assert decisions.count("| sound |") == 1 and SKIPPED in decisions
    assert r.output.count("skipping sound") == 1
    assert "skipping sound: sign in to Hugging Face on Setup to add sound" in r.output


def test_render_mixes_narration_and_music_when_sound_is_skipped(voiced, not_ready):
    from storykit.report import render_all
    d = voiced
    set_story_fields(d, music={"enabled": False})
    r = runner.invoke(app, ["images", "-p", str(d)])
    assert r.exit_code == 0, r.output
    result, _, _ = render_all(StoryProject.load(d), preview=True)
    assert result.video.is_file()
    assert result.sound_note == SKIPPED


def test_status_says_sound_is_skipped(voiced, not_ready):
    set_story_fields(voiced, music={"enabled": False})
    out = runner.invoke(app, ["status", "-p", str(voiced)]).output
    assert "sound: skipped (sign in to Hugging Face on Setup to add sound)" in out
    assert "no sound yet" not in out


def test_status_says_no_sound_yet_when_ready(voiced):
    set_story_fields(voiced, music={"enabled": False})
    out = runner.invoke(app, ["status", "-p", str(voiced)]).output
    assert "sound: no sound yet" in out and "skipped" not in out


def test_studio_stage_row_says_skipped(voiced, not_ready):
    from studio.projects import ProjectRef
    from studio.views.stages import story_stages
    set_story_fields(voiced, music={"enabled": False})
    ref = ProjectRef(kind="story", name=voiced.name, path=voiced)
    rows = {r.id: r for r in story_stages(ref, StoryProject.load(voiced), []).stages}
    assert rows["sound"].skipped is True and rows["sound"].state == "off" and rows["sound"].job is None
    assert rows["voice"].skipped is False


def test_sound_fails_normally_when_ready(mproj_ready):
    from filmkit.backends.fake import FakeBackend
    from filmkit.audio.backend import FakeVoiceBackend
    from storykit.auto import run_auto
    from .test_auto import brains
    from storykit.music.backend import FakeMusicBackend

    class Broken(FakeSoundBackend):
        def generate(self, job):
            raise SoundBackendDown("Stable Audio took longer than 300 s for 'x001'")

    with pytest.raises(StoryError, match="took longer"):
        run_auto(mproj_ready, brains=brains(), image_backend=FakeBackend(), voice_backend=FakeVoiceBackend(),
                 music_backend=FakeMusicBackend(), sound_backend=Broken(), preview=True)
    assert by_id(StoryProject.load(mproj_ready.root))["sound"].state != "off"


@pytest.fixture
def mproj_ready(make_story, monkeypatch):
    from .conftest import TWO_CHAPTERS
    from .test_auto import fast
    for v in ("FILMKIT_FAKE", "FILMKIT_FAKE_VOICE", "FILMKIT_FAKE_BRAIN"):
        monkeypatch.setenv(v, "1")
    return fast(make_story(script=TWO_CHAPTERS))
