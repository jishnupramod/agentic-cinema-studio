import yaml
from typer.testing import CliRunner

from storykit.cli import app
from storykit.music.plan import load_picks
from storykit.project import StoryProject

from .conftest import set_story_fields


runner = CliRunner()



def run(*args, code=0):
    r = runner.invoke(app, list(args))
    assert r.exit_code == code, r.output
    return r


def test_needs_voice_first(boarded2):
    r = run("music", "-p", str(boarded2), code=2)
    assert "voice the lines first" in r.output


def test_music_disabled(voiced):
    cfg = yaml.safe_load((voiced / "story.yaml").read_text())
    cfg["music"] = {"enabled": False}
    (voiced / "story.yaml").write_text(yaml.safe_dump(cfg))
    r = run("music", "-p", str(voiced))
    assert "music is off in story.yaml" in r.output
    assert not (voiced / "music.yaml").exists()


def test_music_flow(voiced):
    set_story_fields(voiced, music={"min_gen_s": 4, "margin_s": 9, "candidates": 2})
    r = run("music", "-p", str(voiced))
    assert (voiced / "music.yaml").is_file()
    assert "music.yaml" in r.output and "m001.bed.wav" in r.output and "m002.bed.wav" in r.output
    assert "approve music" in r.output
    for cue in ("c01", "c02"):
        assert len(list((voiced / "music" / cue).glob("m00?.yaml"))) == 2
    again = run("music", "-p", str(voiced))
    assert len(list((voiced / "music" / "c01").glob("m00?.yaml"))) == 2
    assert "m001.bed.wav" in again.output


def test_cue_filter_unknown(voiced):
    run("music", "--cue", "c09", "-p", str(voiced), code=2)
    run("music", "--cue", "c02", "-p", str(voiced))
    assert not (voiced / "music" / "c01").exists() or not list((voiced / "music" / "c01").glob("m00?.yaml"))


def test_approve_and_force(voiced):
    run("music", "--cue", "c01", "-p", str(voiced))
    run("approve", "music", "c01", "m001", "-p", str(voiced))
    assert load_picks(StoryProject.load(voiced)) == {"c01": "m001"}
    run("approve", "music", "c01", "m009", "-p", str(voiced), code=2)


def test_failed_take_needs_force(voiced):
    run("music", "--cue", "c01", "-p", str(voiced))
    f = voiced / "music" / "c01" / "m001.yaml"
    d = yaml.safe_load(f.read_text())
    d["verdict"], d["reasons"] = "fail", ["vocals"]
    f.write_text(yaml.safe_dump(d))
    r = run("approve", "music", "c01", "m001", "-p", str(voiced), code=2)
    assert "vocals" in r.output
    run("approve", "music", "c01", "m001", "--force", "-p", str(voiced))


def test_reroll_music(voiced):
    run("music", "--cue", "c01", "-p", str(voiced))
    before = len(list((voiced / "music" / "c01").glob("m00?.yaml")))
    assert before == 1
    run("reroll", "c01", "--music", "-p", str(voiced))
    assert len(list((voiced / "music" / "c01").glob("m00?.yaml"))) == before + 1
    assert not (voiced / "music" / "c02" / "m003.yaml").exists()


def test_reroll_argument_errors(voiced):
    run("reroll", "c01", "-p", str(voiced), code=2)
    run("reroll", "b001", "--music", "-p", str(voiced), code=2)
    run("reroll", "b001", "--image", "--music", "-p", str(voiced), code=2)


def test_status_warns_about_a_broken_music_yaml(voiced):
    (voiced / "music.yaml").write_text("cues:\n- id: c01\n  tags: calm\n  bpm: 300\n  key: C major\n",
                                       encoding="utf-8")
    r = run("status", "-p", str(voiced))
    assert "music is not counted until music.yaml is fixed" in r.output
    assert "music.yaml: c01: bpm:" in r.output and "next: acs story music" in r.output


def test_status_music_line_and_next(voiced):
    set_story_fields(voiced, sound={"enabled": False})  # this test is about music
    r = run("status", "-p", str(voiced))
    assert "music: 0/2 picked" in r.output and "next: acs story music" in r.output
    run("music", "-p", str(voiced))
    run("approve", "music", "c01", "m001", "-p", str(voiced))
    r = run("status", "-p", str(voiced))
    assert "music: 1/2 picked" in r.output and "next: acs story approve music" in r.output
    run("approve", "music", "c02", "m001", "-p", str(voiced))
    r = run("status", "-p", str(voiced))
    assert "music: 2/2 picked" in r.output and "next: acs story images" in r.output
