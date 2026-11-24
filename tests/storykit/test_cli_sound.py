import yaml
from filmkit.audio.sfx import FakeSoundBackend, SoundBackendDown
from typer.testing import CliRunner

from storykit.cli import app
from storykit.project import StoryProject
from storykit.report import story_status, write_report
from storykit.sound.plan import load_picks

from .conftest import set_story_fields

runner = CliRunner()


def run(*args, code=0):
    r = runner.invoke(app, list(args))
    assert r.exit_code == code, r.output
    return r


def flat(r):
    return " ".join(r.output.split())


def test_needs_voice_first(boarded2):
    r = run("sound", "-p", str(boarded2), code=2)
    assert "voice the lines first" in flat(r)


def test_sound_disabled(voiced):
    set_story_fields(voiced, sound={"enabled": False})
    r = run("sound", "-p", str(voiced))
    assert "sound is off in story.yaml" in r.output
    assert not (voiced / "sound.yaml").exists()


def test_first_run_drafts_and_stops(voiced):
    r = run("sound", "-p", str(voiced))
    assert "drafted" in r.output and "sound.yaml" in r.output
    assert (voiced / "sound.yaml").is_file()
    assert not (voiced / "sound").exists() or not list((voiced / "sound").rglob("x*.yaml"))


def test_second_run_makes_takes_and_hints(voiced):
    run("sound", "-p", str(voiced))
    r = run("sound", "-p", str(voiced))
    for cue in ("a01", "e01"):
        assert len(list((voiced / "sound" / cue).glob("x00?.yaml"))) == 2
    out = flat(r)
    assert "x001.ready.wav" in out and "x002.ready.wav" in out
    assert "acs story approve sound a01 x001" in out and "acs story approve sound e01 x001" in out
    again = run("sound", "-p", str(voiced))
    assert len(list((voiced / "sound" / "a01").glob("x00?.yaml"))) == 2
    assert "x001.ready.wav" in flat(again)


def test_broken_plan_fails(voiced):
    run("sound", "-p", str(voiced))
    plan = yaml.safe_load((voiced / "sound.yaml").read_text())
    plan["effects"][0]["beat"] = "b999"
    (voiced / "sound.yaml").write_text(yaml.safe_dump(plan))
    r = run("sound", "-p", str(voiced), code=2)
    assert "b999" in r.output


def test_cue_filter_unknown(voiced):
    run("sound", "-p", str(voiced))
    run("sound", "--cue", "e09", "-p", str(voiced), code=2)
    run("sound", "--cue", "e01", "-p", str(voiced))
    assert not list((voiced / "sound" / "a01").glob("x*.yaml"))
    assert list((voiced / "sound" / "e01").glob("x*.yaml"))


def test_approve_force_and_reroll(voiced):
    run("sound", "-p", str(voiced))
    run("sound", "-p", str(voiced))
    run("approve", "sound", "e01", "x001", "-p", str(voiced))
    assert load_picks(StoryProject.load(voiced)) == {"e01": "x001"}
    run("approve", "sound", "e01", "x009", "-p", str(voiced), code=2)
    run("reroll", "e01", "--sound", "-p", str(voiced))
    assert len(list((voiced / "sound" / "e01").glob("x00?.yaml"))) == 3


def test_reroll_after_a_reboard_rerolls_instead_of_planning(voiced):
    """Beats the plan hasn't considered (new after a re-storyboard) are planned by `sound`, not by a reroll."""
    run("sound", "-p", str(voiced))
    run("sound", "-p", str(voiced))
    path = voiced / "sound.yaml"
    plan = yaml.safe_load(path.read_text())
    plan["planned"] = plan["planned"][:1]
    path.write_text(yaml.safe_dump(plan, sort_keys=False))
    before = path.read_text()
    run("reroll", "e01", "--sound", "-p", str(voiced))
    assert len(list((voiced / "sound" / "e01").glob("x00?.yaml"))) == 3
    assert path.read_text() == before


def test_reroll_without_flag_hints(voiced):
    r = run("reroll", "e01", "-p", str(voiced), code=2)
    assert "acs story reroll CUE --sound" in flat(r)
    r = run("reroll", "b001", "--sound", "-p", str(voiced), code=2)
    assert "acs story reroll CUE --sound" in flat(r)


def test_status_and_report(voiced):
    d = voiced
    run("sound", "-p", str(d))
    run("sound", "-p", str(d))
    st = story_status(StoryProject.load(d))
    assert (st.sound_enabled, st.sound_total, st.sound_picked) == (True, 2, 0)
    run("approve", "sound", "a01", "x001", "-p", str(d))
    run("approve", "sound", "e01", "x001", "-p", str(d))
    assert "sound: 2/2 picked" in run("status", "-p", str(d)).output
    text = write_report(StoryProject.load(d), None).read_text()
    assert "## Sound" in text and "x001" in text and "ambience" in text and "effect" in text
    set_story_fields(d, sound={"effect_lufs": -20})  # level change keeps picks fresh; prompt change goes stale
    plan = yaml.safe_load((d / "sound.yaml").read_text())
    plan["effects"][0]["prompt"] = "something else"
    (d / "sound.yaml").write_text(yaml.safe_dump(plan))
    st = story_status(StoryProject.load(d))
    assert st.sound_stale == ["e01"]
    assert "stale: e01" in run("status", "-p", str(d)).output


def test_status_broken_sound_plan_warns(voiced):
    set_story_fields(voiced, music={"enabled": False})
    run("sound", "-p", str(voiced))
    (voiced / "sound.yaml").write_text("effects: [nonsense]\n")
    st = story_status(StoryProject.load(voiced))
    assert any("sound.yaml" in w for w in st.warnings)
    assert st.next_command == "acs story sound"


def test_status_without_plan_asks_for_sound(voiced):
    st = story_status(StoryProject.load(voiced))
    assert st.sound_no_plan and st.next_command == "acs story music"
    run("music", "-p", str(voiced))
    run("approve", "music", "c01", "m001", "-p", str(voiced))
    run("approve", "music", "c02", "m001", "-p", str(voiced))
    st = story_status(StoryProject.load(voiced))
    assert st.next_command == "acs story sound"
    assert "sound: no sound yet" in run("status", "-p", str(voiced)).output


def test_missing_runtime_fails_before_making_anything(voiced, tmp_path, monkeypatch):
    run("sound", "-p", str(voiced))
    monkeypatch.delenv("FILMKIT_FAKE")
    monkeypatch.delenv("STORYKIT_FAKE_SOUND", raising=False)
    set_story_fields(voiced, sound={"runtime": str(tmp_path / "none")})
    r = run("sound", "-p", str(voiced), code=2)
    assert "no Stable Audio runtime" in flat(r)
    assert not (voiced / "sound").exists() or not list((voiced / "sound").rglob("x*.yaml"))


def test_a_gated_licence_stops_the_run_after_one_attempt(voiced, monkeypatch):
    run("sound", "-p", str(voiced))
    backend = FakeSoundBackend()

    def gated(job):
        backend.jobs.append(job)
        raise SoundBackendDown("Stable Audio 3 needs its licence accepted: open "
                               "https://huggingface.co/stabilityai/stable-audio-3-small-sfx")

    backend.generate = gated
    monkeypatch.setattr("storykit.cli._make_sound_backend", lambda p: backend)
    r = run("sound", "-p", str(voiced), code=2)
    assert "https://huggingface.co/stabilityai/stable-audio-3-small-sfx" in flat(r)
    assert len(backend.jobs) == 1


def test_unknown_beats_after_a_reboard_say_how_to_recover(voiced):
    run("sound", "-p", str(voiced))
    plan = yaml.safe_load((voiced / "sound.yaml").read_text())
    plan["effects"][0]["beat"] = "b999"
    (voiced / "sound.yaml").write_text(yaml.safe_dump(plan))
    r = run("sound", "-p", str(voiced), code=2)
    assert "unknown beat b999" in flat(r)
    assert "delete sound.yaml to have it drafted again" in flat(r)
