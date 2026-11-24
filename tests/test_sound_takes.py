import pytest
import yaml

from filmkit.audio.backend import FakeVoiceBackend
from filmkit.audio.sfx import FakeSoundBackend, SoundBackendDown
from filmkit.project import Project, ProjectError
from filmkit.sound import plan as sp
from filmkit.sound import takes as ft


def _film(make_project, effects=None, name="film"):
    p = Project.load(make_project(name))
    (p.root / "sound.yaml").write_text(yaml.safe_dump({
        "ambience": [{"id": "a01", "first": "s01_sh01", "last": "s02_sh01", "prompt": "sea wind"}],
        "effects": effects if effects is not None else
        [{"id": "e01", "shot": "s01_sh02", "at": 0.2, "seconds": 2, "prompt": "door creak"}]}, sort_keys=False))
    return p


def test_make_requests_lengths_and_auto_picks(make_project):
    p, be = _film(make_project), FakeSoundBackend()
    out = ft.run_sound(p, be, FakeVoiceBackend())
    assert [(o.cue, o.made, o.state) for o in out] == [("a01", 2, "fresh"), ("e01", 2, "fresh")]
    assert [j.seconds for j in be.jobs] == [8.0, 8.0, 2.0, 2.0]          # 3 shots × 1 s + 5; effect seconds
    assert sp.load_picks(p) == {"a01": "x001", "e01": "x001"}
    assert ft.cue_audio(p, sp.load_plan(p).cue("e01")).is_file()


def test_rerun_makes_nothing_and_reroll_adds_one(make_project):
    p = _film(make_project)
    ft.run_sound(p, FakeSoundBackend(), FakeVoiceBackend())
    assert [o.made for o in ft.run_sound(p, FakeSoundBackend(), FakeVoiceBackend())] == [0, 0]
    (o,) = ft.run_sound(p, FakeSoundBackend(), FakeVoiceBackend(), cue_ids=["e01"], force_new=True, attempts_max=1)
    assert o.made == 1 and o.candidates == ["x001", "x002", "x003"] and sp.load_picks(p)["e01"] == "x001"


def test_editing_a_prompt_makes_the_pick_stale_and_remakes(make_project):
    p = _film(make_project)
    ft.run_sound(p, FakeSoundBackend(), FakeVoiceBackend())
    data = yaml.safe_load((p.root / "sound.yaml").read_text())
    data["effects"][0]["prompt"] = "a heavier door"
    (p.root / "sound.yaml").write_text(yaml.safe_dump(data))
    assert ft.cue_state(p, sp.load_plan(p).cue("e01")) == "stale"
    (o,) = ft.run_sound(p, FakeSoundBackend(), FakeVoiceBackend(), cue_ids=["e01"])
    assert o.made == 2 and sp.load_picks(p)["e01"] == "x003"


def test_failed_checks_are_left_for_the_user(make_project):
    p = _film(make_project)

    class Talky(FakeVoiceBackend):
        def transcribe(self, wav, language=None):
            return "hello there my friend"
    (o, e) = ft.run_sound(p, FakeSoundBackend(), Talky(), cue_ids=["a01", "e01"])
    assert o.state == "needs_you" and e.state == "needs_you" and "a01" not in sp.load_picks(p)
    with pytest.raises(ValueError):
        ft.approve_sound(p, "a01", "x001")
    ft.approve_sound(p, "a01", "x001", force=True)
    assert ft.cue_state(p, sp.load_plan(p).cue("a01")) == "needs_you"


def test_approve_errors(make_project):
    p = _film(make_project)
    with pytest.raises(ProjectError, match="no take"):
        ft.approve_sound(p, "e01", "x009")


def test_unknown_cue_and_bad_plan(make_project):
    p = _film(make_project)
    with pytest.raises(ProjectError, match="no sound cue 'e09'"):
        ft.run_sound(p, FakeSoundBackend(), FakeVoiceBackend(), cue_ids=["e09"])
    p2 = _film(make_project, effects=[{"id": "e01", "shot": "gone", "seconds": 2, "prompt": "x"}], name="other")
    with pytest.raises(ProjectError, match="unknown shot gone"):
        ft.run_sound(p2, FakeSoundBackend(), FakeVoiceBackend())


def test_backend_down_stops_the_run(make_project):
    class Gated(FakeSoundBackend):
        def generate(self, job):
            raise SoundBackendDown("accept the licence")
    p = _film(make_project)
    with pytest.raises(SoundBackendDown):
        ft.run_sound(p, Gated(), FakeVoiceBackend())
    assert len(ft.takes_of(p, "a01")) == 1 and ft.takes_of(p, "e01") == []
