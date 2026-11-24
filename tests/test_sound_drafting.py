import pytest
import yaml

from filmkit.backends.fake import FakeBackend
from filmkit.brain import BrainError
from filmkit.brain.sound_plan import AmbienceDraft, EffectDraft, FakeFilmSoundPlanner
from filmkit.pipeline import run_keyframes, run_videos
from filmkit.project import Project, ProjectError
from filmkit.sound import plan as sp
from filmkit.sound.drafting import plan_sound, shot_briefs, tidy_ambience, tidy_effects
from filmkit.state import approve
from filmkit.timeline import build_film_timeline

from .conftest import approve_videos


def _film(make_project, shots=None):
    return approve_videos(make_project(), shots)


def test_first_plan_drafts_ambience_and_effects_per_scene(make_project):
    p = _film(make_project)
    r = plan_sound(p, FakeFilmSoundPlanner())
    assert r.created and r.ambience == ["a01"] and r.effects == ["e01", "e02"] and r.failed == []
    plan = sp.load_plan(p)
    assert [(e.shot, e.video) for e in plan.effects] == [("s01_sh01", "v001"), ("s02_sh01", "v001")]
    assert sp.load_watched(p) == {"s01_sh01": "v001", "s01_sh02": "v001", "s02_sh01": "v001"}
    again = plan_sound(Project.load(p.root), FakeFilmSoundPlanner())
    assert not again.created and again.effects == [] and again.watched == []


def test_shots_without_video_are_not_watched_but_get_ambience(make_project):
    p = _film(make_project, shots=("s01_sh01",))
    r = plan_sound(p, FakeFilmSoundPlanner())
    assert r.ambience == ["a01"] and r.watched == ["s01_sh01"]
    assert sp.load_plan(p).ambience[0].last == "s02_sh01"


def test_reapproved_shot_is_watched_again_and_old_effect_mistimed(make_project):
    p = _film(make_project)
    plan_sound(p, FakeFilmSoundPlanner())
    run_videos(p, FakeBackend(), ["s01_sh01"], log=lambda *a: None)   # a second video take for an approved shot
    approve(p, "s01_sh01", "v002")
    p = Project.load(p.root)
    r = plan_sound(p, FakeFilmSoundPlanner())
    assert r.watched == ["s01_sh01"] and r.effects == ["e03"]
    plan = sp.load_plan(p)
    assert sp.mistimed(plan, p) == {"e01": ("v001", "v002")}
    assert [e.id for e in plan.effects] == ["e01", "e02", "e03"]       # appended, nothing changed


def test_a_failed_scene_stays_unwatched_and_others_continue(make_project):
    class Flaky(FakeFilmSoundPlanner):
        def effects(self, title, style, scene, shots):
            if scene == "s01":
                raise BrainError("timeout", "slow")
            return super().effects(title, style, scene, shots)
    p = _film(make_project)
    r = plan_sound(p, Flaky())
    assert r.failed and r.failed[0][0] == "s01" and r.watched == ["s02_sh01"]
    assert set(sp.load_watched(p)) == {"s02_sh01"}


def test_ambience_failure_writes_nothing(make_project):
    class Dead(FakeFilmSoundPlanner):
        def ambience(self, *a):
            raise BrainError("timeout", "slow")
    p = _film(make_project)
    with pytest.raises(BrainError):
        plan_sound(p, Dead())
    assert not sp.plan_path(p).exists()


def test_an_invalid_plan_blocks(make_project):
    p = _film(make_project)
    sp.plan_path(p).write_text(yaml.safe_dump({"effects": [{"id": "e01", "shot": "gone", "seconds": 2,
                                                            "prompt": "x"}]}))
    with pytest.raises(ProjectError, match="unknown shot gone"):
        plan_sound(p, FakeFilmSoundPlanner())


def test_tidy_ambience_rules(make_project):
    p = _film(make_project)
    got, notes = tidy_ambience([AmbienceDraft("s01_sh02", "s02_sh01", "b"), AmbienceDraft("s01_sh01", "s01_sh02", "a"),
                                AmbienceDraft("s02_sh01", "s01_sh01", "c"), AmbienceDraft("x", "s01_sh01", "d"),
                                AmbienceDraft("s02_sh01", "s02_sh01", "  ")], p)
    assert [(c.id, c.first, c.last, c.prompt) for c in got] == [("a01", "s01_sh01", "s01_sh02", "a")]
    assert len(notes) == 4


def test_tidy_effects_rules(make_project):
    p = _film(make_project)
    tl = build_film_timeline(p)
    briefs = shot_briefs(p, tl, [p.shot("s01_sh01"), p.shot("s01_sh02")], frames=False)
    got, notes = tidy_effects([EffectDraft("s02_sh01", 0.1, 2, "out of call"), EffectDraft("s01_sh01", -1, 0, "a"),
                               EffectDraft("s01_sh01", 0.5, 2, "second for shot"),
                               EffectDraft("s01_sh02", 99, 30, "late")], briefs, p, first_n=4)
    assert [(c.id, c.shot, c.video, c.at, c.seconds) for c in got] == [
        ("e04", "s01_sh01", "v001", 0.0, 1.0),
        ("e05", "s01_sh02", "v001", pytest.approx(briefs[1].length_s - 0.1), 10.0)]
    assert len(notes) == 2


def test_effect_briefs_carry_the_reviews_frames(make_project):
    p = _film(make_project)
    (b,) = shot_briefs(p, build_film_timeline(p), [p.shot("s01_sh01")], frames=True)
    assert b.frames and all(path.parent == p.frames_dir("s01_sh01", "v001") for _, path in b.frames)
    assert b.frames[0][0] == "0.00s" and b.location.startswith("Lighthouse — ")


def test_replanning_after_deleting_sound_yaml_drafts_effects_again(make_project):
    p = _film(make_project)
    plan_sound(p, FakeFilmSoundPlanner())
    (p.root / "sound.yaml").unlink()
    r = plan_sound(Project.load(p.root), FakeFilmSoundPlanner())
    assert r.created and r.ambience == ["a01"] and r.effects == ["e01", "e02"]


def test_created_plan_with_no_ambience_says_how_to_try_again(make_project):
    class Silent(FakeFilmSoundPlanner):
        def ambience(self, title, style, shots):
            return []
    p = _film(make_project)
    r = plan_sound(p, Silent())
    assert "no ambience drafted — delete sound.yaml to try again" in r.notes


def test_an_edit_made_while_the_brain_drafts_is_kept(make_project):
    """plan_sound re-reads sound.yaml under its lock before appending, so a cue edited while the brain drafted
    a scene's effects (a studio edit) is not reverted, and new ids follow the plan on disk."""
    from filmkit.edit import edit_sound_cue
    p = _film(make_project)
    plan_sound(p, FakeFilmSoundPlanner())
    run_videos(p, FakeBackend(), ["s01_sh01"], log=lambda *a: None)
    approve(p, "s01_sh01", "v002")
    p = Project.load(p.root)

    class Editing(FakeFilmSoundPlanner):
        def effects(self, title, style, scene, shots):
            edit_sound_cue(Project.load(p.root), "e01", {"prompt": "a gull cries"},
                           {"prompt": sp.load_plan(p).effects[0].prompt})
            edit_sound_cue(Project.load(p.root), "a01", {"prompt": "waves on rocks"},
                           {"prompt": sp.load_plan(p).ambience[0].prompt})
            return super().effects(title, style, scene, shots)

    r = plan_sound(p, Editing())
    plan = sp.load_plan(p)
    assert r.effects == ["e03"]
    assert [e.id for e in plan.effects] == ["e01", "e02", "e03"]
    assert plan.effects[0].prompt == "a gull cries" and plan.ambience[0].prompt == "waves on rocks"
