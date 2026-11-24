import pytest
import yaml

from filmkit.project import Project, ProjectError
from filmkit.sound import plan as sp
from filmkit.timeline import FilmTimeline, ShotSpan


def _write(root, data):
    (root / "sound.yaml").write_text(yaml.safe_dump(data, sort_keys=False))


def _p(make_project):
    return Project.load(make_project())


AMB = {"id": "a01", "first": "s01_sh01", "last": "s01_sh02", "prompt": "sea wind"}
EFF = {"id": "e01", "shot": "s01_sh02", "video": "v001", "at": 0.5, "seconds": 2, "prompt": "door creak"}


def test_absent_and_valid(make_project):
    p = _p(make_project)
    assert sp.load_plan(p) is None
    _write(p.root, {"ambience": [AMB], "effects": [EFF]})
    plan = sp.load_plan(p)
    assert [c.id for c in plan.cues()] == ["a01", "e01"] and sp.plan_problems(plan, p) == []
    assert sp.kind_of(plan.cue("a01")) == "ambience" and sp.kind_of(plan.cue("e01")) == "effect"


@pytest.mark.parametrize("bad, needle", [
    ({**EFF, "seconds": 0}, "seconds"), ({**EFF, "at": -1}, "at"), ({**EFF, "video": "k001"}, "video"),
    ({**EFF, "prompt": "  "}, "prompt"), ({**EFF, "id": "x1"}, "id"),
])
def test_field_problems_are_listed(make_project, bad, needle):
    p = _p(make_project)
    _write(p.root, {"effects": [bad]})
    with pytest.raises(ProjectError, match=needle):
        sp.load_plan(p)


def test_plan_problems(make_project):
    p = _p(make_project)
    _write(p.root, {"ambience": [AMB, {**AMB, "id": "a02", "first": "s01_sh02", "last": "s02_sh01"},
                                 {**AMB, "id": "a03", "first": "s02_sh01", "last": "s01_sh01"}],
                    "effects": [EFF, {**EFF, "id": "e01"}, {**EFF, "id": "e02", "shot": "gone"}]})
    probs = sp.plan_problems(sp.load_plan(p), p)
    assert "sound.yaml: a02 overlaps a01" in probs
    assert "sound.yaml: a03: s02_sh01 comes after s01_sh01" in probs
    assert "sound.yaml: duplicate id e01" in probs
    assert "sound.yaml: e02: unknown shot gone" in probs
    assert sp.problems_message(probs).endswith(sp.STALE_PLAN_HINT)


def test_touching_ranges_are_fine(make_project):
    p = _p(make_project)
    _write(p.root, {"ambience": [AMB, {**AMB, "id": "a02", "first": "s02_sh01", "last": "s02_sh01"}]})
    assert sp.plan_problems(sp.load_plan(p), p) == []


def test_write_round_trips_and_drops_null_video(make_project):
    p = _p(make_project)
    plan = sp.SoundPlan(effects=[sp.EffectCue(id="e01", shot="s01_sh01", at=0, seconds=1, prompt="tap")])
    sp.write_plan(p, plan)
    assert "video" not in (p.root / "sound.yaml").read_text()
    assert sp.load_plan(p) == plan


def test_picks_and_watched(make_project):
    p = _p(make_project)
    assert sp.load_picks(p) == {} and sp.load_watched(p) == {}
    sp.set_pick(p, "e01", "x002")
    sp.set_watched(p, {"s01_sh01": "v001"})
    sp.set_watched(p, {"s01_sh02": "v003"})
    assert sp.load_picks(p) == {"e01": "x002"}
    assert sp.load_watched(p) == {"s01_sh01": "v001", "s01_sh02": "v003"}


def _approve_videos(p, mapping):
    for shot_id, vid in mapping.items():
        p.update_shot(shot_id, lambda s, v=vid: setattr(s.approved, "video", v))


def test_needs_watching_and_mistimed(make_project):
    p = _p(make_project)
    _approve_videos(p, {"s01_sh01": "v001", "s01_sh02": "v002"})
    assert [s.id for s in sp.needs_watching(p)] == ["s01_sh01", "s01_sh02"]
    sp.set_watched(p, {"s01_sh01": "v001", "s01_sh02": "v001"})
    assert [s.id for s in sp.needs_watching(p)] == ["s01_sh02"]
    _write(p.root, {"effects": [EFF, {**EFF, "id": "e02", "shot": "s01_sh01", "video": None}]})
    plan = sp.load_plan(p)
    assert sp.mistimed(plan, p) == {"e01": ("v001", "v002")}
    assert sp.mistimed_message("e01", "s01_sh02", "v001", "v002") == (
        "e01: timed against v001, s01_sh02 now uses v002 — delete it, or set video: v002 to keep it")


def test_effect_whose_shot_lost_its_video_is_mistimed(make_project):
    p = _p(make_project)
    _write(p.root, {"effects": [EFF]})
    plan = sp.load_plan(p)
    assert p.shot("s01_sh02").approved.video is None
    assert sp.mistimed(plan, p) == {"e01": ("v001", None)}
    assert sp.mistimed_message("e01", "s01_sh02", "v001", None) == (
        "e01: timed against v001, s01_sh02 has no approved video now — delete it, or keep it and plan again "
        "once the shot has a video")


def test_unknown_top_level_key_is_one_plain_line(make_project):
    p = _p(make_project)
    _write(p.root, {"music": [], "effects": []})
    with pytest.raises(ProjectError) as e:
        sp.load_plan(p)
    assert str(e.value) == "sound.yaml: unknown key 'music' (expected ambience: and effects:)"


def test_windows_and_effect_times(make_project):
    p = _p(make_project)
    tl = FilmTimeline([ShotSpan(s, i * 16, 16, 16, None) for i, s in enumerate(p.shots)], 16)
    assert sp.ambience_window(tl, sp.AmbienceCue(**AMB)) == (0.0, 2.0)
    assert sp.effect_time(tl, sp.EffectCue(**EFF)) == pytest.approx(1.5)
    assert sp.effect_time(tl, sp.EffectCue(**{**EFF, "at": 9})) == pytest.approx(1.95)
    assert sp.effect_time(tl, sp.EffectCue(**{**EFF, "shot": "gone"})) is None
