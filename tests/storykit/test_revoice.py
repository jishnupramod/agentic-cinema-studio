import yaml
from typer.testing import CliRunner

from filmkit.audio.voices import VoiceSpec, load_voice_at, save_voice_at
from storykit.cast import revoice_story
from storykit.cli import app
from storykit.project import StoryProject


def make_voice(vdir, source="design"):
    (vdir / "auditions").mkdir(parents=True)
    (vdir / "auditions" / "a001.wav").write_bytes(b"RIFF")
    (vdir / "reference.wav").write_bytes(b"RIFFref")
    save_voice_at(vdir, VoiceSpec(description="A dry voice. Slow.", instruct="male, low pitch", source=source,
                                  engine="voicestudio:omnivoice", seed=5, ref_text="Hi.", approved="a001"))


def test_revoice_sets_designed_voices_aside_and_switches_engine(make_story):
    p: StoryProject = make_story()
    make_voice(p.voice_dir("narrator"))
    ids = revoice_story(p)
    assert ids == ["narrator"]
    spec = load_voice_at(p.voice_dir("narrator"))
    assert (spec.description, spec.instruct, spec.approved, spec.seed, spec.ref_text, spec.engine) == \
        ("A dry voice. Slow.", "", None, None, "", None)
    assert not (p.voice_dir("narrator") / "reference.wav").exists()
    prev = [d for d in p.cast_dir("narrator").iterdir() if d.name.startswith("voice.prev-")]
    assert len(prev) == 1 and (prev[0] / "reference.wav").read_bytes() == b"RIFFref"
    assert (prev[0] / "auditions" / "a001.wav").exists() and (prev[0] / "voice.yaml").exists()
    data = yaml.safe_load((p.root / "story.yaml").read_text())
    assert data["voice"]["engine"] == "qwen3" and data["title"] == "Test Story"


def test_a_recorded_voice_is_never_moved(make_story):
    p = make_story()
    make_voice(p.voice_dir("narrator"), source="clone")
    assert revoice_story(p) == []
    assert (p.voice_dir("narrator") / "reference.wav").read_bytes() == b"RIFFref"
    assert load_voice_at(p.voice_dir("narrator")).engine is None


def test_cli_revoice_prints_next_steps(make_story):
    p = make_story()
    make_voice(p.voice_dir("narrator"))
    r = CliRunner().invoke(app, ["revoice", "-p", str(p.root)])
    assert r.exit_code == 0, r.output
    assert "re-voicing with qwen3: set aside narrator" in r.output
    assert "acs story cast" in r.output


def test_cli_revoice_refuses_an_empty_engine(make_story):
    p = make_story()
    r = CliRunner().invoke(app, ["revoice", "--engine", " ", "-p", str(p.root)])
    assert r.exit_code == 1
    assert "engine" in r.output


def test_a_malformed_voice_yaml_stops_the_revoice_before_anything_changes(make_story):
    p = make_story()
    make_voice(p.voice_dir("narrator"))
    bad = p.voice_dir("zed")
    bad.mkdir(parents=True)
    (bad / "voice.yaml").write_text("description: [unclosed\n")
    before = (p.root / "story.yaml").read_text()
    r = CliRunner().invoke(app, ["revoice", "-p", str(p.root)])
    assert r.exit_code == 1 and "Traceback" not in r.output
    assert (p.root / "story.yaml").read_text() == before
    assert (p.voice_dir("narrator") / "reference.wav").exists()
    assert not list(p.root.glob("cast/*/voice.prev-*"))


import pytest


@pytest.mark.parametrize("voice,want", [(None, "omnivoice"), ({"language": "en"}, "omnivoice"),
                                        ({"engine": "qwen3"}, "qwen3")])
def test_a_story_without_an_engine_line_keeps_omnivoice(make_story, voice, want):
    p = make_story()
    data = yaml.safe_load((p.root / "story.yaml").read_text())
    if voice is not None:
        data["voice"] = voice
    (p.root / "story.yaml").write_text(yaml.safe_dump(data, sort_keys=False))
    assert StoryProject.load(p.root).story.voice.engine == want


def test_a_non_mapping_voice_block_is_a_clean_story_error(make_story):
    from storykit.project import StoryError
    p = make_story()
    data = yaml.safe_load((p.root / "story.yaml").read_text())
    data["voice"] = "qwen3"                                   # a hand-edit that forgot the mapping
    (p.root / "story.yaml").write_text(yaml.safe_dump(data, sort_keys=False))
    with pytest.raises(StoryError, match="voice"):
        StoryProject.load(p.root)


def test_storykit_new_writes_qwen3(tmp_path):
    d, src = tmp_path / "n", tmp_path / "src.md"
    src.write_text("# T\n\n## One\n\nHello there.\n", encoding="utf-8")
    r = CliRunner().invoke(app, ["new", str(d), "--script", str(src), "--title", "T"])
    assert r.exit_code == 0, r.output
    assert yaml.safe_load((d / "story.yaml").read_text())["voice"]["engine"] == "qwen3"
    assert StoryProject.load(d).story.voice.engine == "qwen3"
