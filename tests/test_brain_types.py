from datetime import datetime

import pytest

from filmkit.brain import (
    CHECKS,
    Attempt,
    BrainError,
    Check,
    Problem,
    Review,
    Revision,
    clamp_revision,
    finalize_review,
    read_review,
    write_review,
)
from filmkit.brain.fake import FakeBrain
from filmkit.models import Shot, TakeOverrides, TakeRecord
from filmkit.project import Project


def _shot(**kw):
    defaults = dict(id="s01_sh01", scene="s01", duration=4, action="Mira waves")
    defaults.update(kw)
    return Shot(**defaults)


# --- Check / Problem / Review basics --------------------------------------

def test_checks_tuple_contents():
    assert CHECKS == ("identity", "cast", "action", "style", "artifacts", "continuity")


def test_review_blockers_and_minors_properties():
    review = Review(
        take_id="k001",
        shot_id="s01_sh01",
        verdict="fail",
        checks={c: Check(ok=True) for c in CHECKS},
        problems=[
            Problem(severity="blocker", what="a"),
            Problem(severity="minor", what="b"),
            Problem(severity="minor", what="c"),
        ],
    )
    assert review.blockers == 1
    assert review.minors == 2


# --- BrainError -------------------------------------------------------------

def test_brain_error_unavailable_for_usage_limit():
    err = BrainError("usage_limit", "quota exceeded")
    assert err.kind == "usage_limit"
    assert err.unavailable is True
    assert str(err) == "quota exceeded"


def test_brain_error_not_unavailable_for_timeout():
    err = BrainError("timeout", "took too long")
    assert err.unavailable is False


# --- finalize_review ---------------------------------------------------------

def test_finalize_review_recomputes_fail_when_blocker_present_despite_model_pass():
    raw = {
        "verdict": "pass",
        "checks": {"identity": {"ok": False, "note": "wrong face"}},
        "problems": [{"severity": "blocker", "what": "face wrong", "frames": ["f1"]}],
        "summary": "looks fine",
    }
    review = finalize_review(
        raw, shot_id="s01_sh01", take_id="k001", kind="keyframe",
        model="claude", prompt_version="v1", frames_shown=["f1", "f2"],
    )
    assert review.verdict == "fail"
    assert "[verdict corrected from pass]" in review.summary
    assert review.blockers == 1
    assert review.minors == 0
    assert review.checks["identity"].ok is False
    assert review.take_id == "k001"
    assert review.shot_id == "s01_sh01"
    assert review.model == "claude"
    assert review.prompt_version == "v1"
    assert review.frames_shown == ["f1", "f2"]
    assert review.created is not None
    datetime.fromisoformat(review.created)  # must be a valid ISO-8601 string


def test_finalize_review_recomputes_pass_when_only_minors_despite_model_fail():
    raw = {
        "verdict": "fail",
        "checks": {},
        "problems": [{"severity": "minor", "what": "small nit"}],
        "summary": "",
    }
    review = finalize_review(
        raw, shot_id="s01_sh01", take_id="v001", kind="video",
        model=None, prompt_version=None, frames_shown=[],
    )
    assert review.verdict == "pass"
    assert "[verdict corrected from fail]" in review.summary


def test_finalize_review_no_correction_note_when_verdict_agrees():
    raw = {"verdict": "pass", "problems": []}
    review = finalize_review(
        raw, shot_id="s01_sh01", take_id="k001", kind="keyframe",
        model=None, prompt_version=None, frames_shown=[],
    )
    assert review.verdict == "pass"
    assert "corrected" not in review.summary


def test_finalize_review_fills_missing_checks():
    raw = {"problems": []}
    review = finalize_review(
        raw, shot_id="s01_sh01", take_id="k001", kind="keyframe",
        model=None, prompt_version=None, frames_shown=[],
    )
    for name in CHECKS:
        assert review.checks[name].ok is True
    assert review.verdict == "pass"


def test_finalize_review_forces_keyframe_continuity_ok():
    raw = {
        "checks": {"continuity": {"ok": False, "note": "cut jump"}},
        "problems": [],
    }
    review = finalize_review(
        raw, shot_id="s01_sh01", take_id="k001", kind="keyframe",
        model=None, prompt_version=None, frames_shown=[],
    )
    assert review.checks["continuity"].ok is True


def test_finalize_review_does_not_force_continuity_for_video():
    raw = {
        "checks": {"continuity": {"ok": False, "note": "cut jump"}},
        "problems": [],
    }
    review = finalize_review(
        raw, shot_id="s01_sh01", take_id="v001", kind="video",
        model=None, prompt_version=None, frames_shown=[],
    )
    assert review.checks["continuity"].ok is False


# --- clamp_revision: duration rules ------------------------------------------

def test_clamp_revision_duration_dropped_when_not_shorter():
    shot = _shot(duration=4)
    result = clamp_revision(Revision(prompt="new wording", duration=5), shot, "video", 2, [])
    assert result.duration is None
    assert result.prompt == "new wording"


def test_clamp_revision_duration_kept_when_shorter_and_above_min():
    shot = _shot(duration=4)
    result = clamp_revision(Revision(prompt="new wording", duration=3), shot, "video", 2, [])
    assert result.duration == 3


def test_clamp_revision_duration_raised_to_min():
    shot = _shot(duration=4)
    result = clamp_revision(Revision(prompt="new wording", duration=1), shot, "video", 2, [])
    assert result.duration == 2


def test_clamp_revision_duration_dropped_for_keyframe_kind():
    shot = _shot(duration=4)
    result = clamp_revision(Revision(prompt="new wording", duration=1), shot, "keyframe", 2, [])
    assert result.duration is None


def test_clamp_revision_duration_dropped_when_raised_value_meets_shot_duration():
    shot = _shot(duration=2)
    result = clamp_revision(Revision(prompt="new wording", duration=1), shot, "video", 2, [])
    assert result.duration is None


# --- clamp_revision: end_frame rules ------------------------------------------

def test_clamp_revision_end_frame_dropped_when_not_hold():
    shot = _shot(end_frame=None)
    result = clamp_revision(Revision(prompt="new wording", end_frame="k003"), shot, "video", 2, [])
    assert result.end_frame is None


def test_clamp_revision_end_frame_dropped_for_keyframe_kind():
    shot = _shot(end_frame=None)
    result = clamp_revision(Revision(prompt="new wording", end_frame="hold"), shot, "keyframe", 2, [])
    assert result.end_frame is None


def test_clamp_revision_end_frame_dropped_when_shot_already_has_one():
    shot = _shot(end_frame="hold")
    result = clamp_revision(Revision(prompt="new wording", end_frame="hold"), shot, "video", 2, [])
    assert result.end_frame is None


def test_clamp_revision_end_frame_kept_when_hold_video_and_no_existing():
    shot = _shot(end_frame=None)
    result = clamp_revision(Revision(prompt="new wording", end_frame="hold"), shot, "video", 2, [])
    assert result.end_frame == "hold"


# --- clamp_revision: repeated / empty prompt & "nothing new to try" ----------

def test_clamp_revision_empty_prompt_and_no_structure_returns_none():
    shot = _shot(duration=4)
    result = clamp_revision(Revision(prompt="   "), shot, "video", 2, [])
    assert result is None


def test_clamp_revision_repeated_prompt_and_no_structure_returns_none():
    shot = _shot(duration=4)
    tried = [Attempt(take_id="k001", prompt="orig", overrides=TakeOverrides(prompt="Make it brighter"), review=None)]
    result = clamp_revision(Revision(prompt="  make it BRIGHTER  "), shot, "keyframe", 2, tried)
    assert result is None


def test_clamp_revision_repeated_prompt_with_shorter_duration_returns_overrides_with_null_prompt():
    shot = _shot(duration=4)
    tried = [Attempt(take_id="v001", prompt="orig", overrides=TakeOverrides(prompt="Make it brighter"), review=None)]
    result = clamp_revision(Revision(prompt="make it brighter", duration=3), shot, "video", 2, tried)
    assert result is not None
    assert result.prompt is None
    assert result.duration == 3


def test_clamp_revision_new_prompt_is_kept_verbatim_stripped():
    shot = _shot(duration=4)
    result = clamp_revision(Revision(prompt="  a genuinely new prompt  "), shot, "video", 2, [])
    assert result.prompt == "a genuinely new prompt"


def test_clamp_revision_ignores_earlier_attempts_with_no_override_prompt():
    shot = _shot(duration=4)
    tried = [Attempt(take_id="k001", prompt="orig", overrides=None, review=None)]
    result = clamp_revision(Revision(prompt="brand new"), shot, "keyframe", 2, tried)
    assert result.prompt == "brand new"


# --- write_review / read_review ----------------------------------------------

def test_write_review_read_review_roundtrip(make_project):
    project = Project.load(make_project())
    review = finalize_review(
        {"problems": []}, shot_id="s01_sh01", take_id="k001", kind="keyframe",
        model="claude", prompt_version="v1", frames_shown=["a.jpg"],
    )
    write_review(project, review)
    path = project.review_path("s01_sh01", "k001")
    assert path.exists()
    assert not list(path.parent.glob("*.tmp"))

    loaded = read_review(project, "s01_sh01", "k001")
    assert loaded == review


def test_read_review_returns_none_when_absent(make_project):
    project = Project.load(make_project())
    assert read_review(project, "s01_sh01", "k999") is None


def test_read_review_treats_a_corrupt_review_file_as_absent(make_project):
    """A review file truncated by a crash mid-write must not take down every command
    that reads reviews — the take simply counts as unreviewed."""
    project = Project.load(make_project())
    path = project.review_path("s01_sh01", "k001")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"take_id": "k001", "shot_id": "s0')

    assert read_review(project, "s01_sh01", "k001") is None


def test_read_review_treats_a_wrongly_shaped_review_file_as_absent(make_project):
    project = Project.load(make_project())
    path = project.review_path("s01_sh01", "k001")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"verdict": "banana"}')

    assert read_review(project, "s01_sh01", "k001") is None


# --- FakeBrain ----------------------------------------------------------------

def test_fake_brain_name():
    assert FakeBrain().name == "fake"


def test_fake_brain_review_keyframe_queue_then_default_pass(make_project):
    project = Project.load(make_project())
    shot = project.shot("s01_sh01")
    take = TakeRecord(take_id="k001", shot_id=shot.id, outcome="ok", file="k001.png")
    brain = FakeBrain(reviews={
        "s01_sh01/keyframe": [{"problems": [{"severity": "blocker", "what": "bad"}]}],
    })

    first = brain.review_keyframe(project, shot, take)
    assert first.verdict == "fail"

    second = brain.review_keyframe(project, shot, take)  # queue exhausted -> default pass
    assert second.verdict == "pass"
    assert second.problems == []

    assert brain.calls == [
        ("review_keyframe", "s01_sh01", "k001"),
        ("review_keyframe", "s01_sh01", "k001"),
    ]


def test_fake_brain_review_video_uses_video_key(make_project):
    project = Project.load(make_project())
    shot = project.shot("s01_sh01")
    take = TakeRecord(take_id="v001", shot_id=shot.id, outcome="ok", file="v001.mp4")
    brain = FakeBrain(reviews={
        "s01_sh01/video": [{"verdict": "fail", "problems": [{"severity": "minor", "what": "x"}]}],
        "s01_sh01/keyframe": [{"problems": [{"severity": "blocker", "what": "should not be used"}]}],
    })

    review = brain.review_video(project, shot, take)
    assert review.verdict == "pass"  # corrected: only a minor problem
    assert "[verdict corrected from fail]" in review.summary
    assert brain.calls == [("review_video", "s01_sh01", "v001")]


def test_fake_brain_default_revision_prompts_increase(make_project):
    project = Project.load(make_project())
    shot = project.shot("s01_sh01")
    brain = FakeBrain()

    rev1 = brain.revise(project, shot, "keyframe", [])
    rev2 = brain.revise(project, shot, "keyframe", [])
    assert rev1.prompt == "retry 1"
    assert rev2.prompt == "retry 2"
    assert brain.calls == [("revise", "s01_sh01", ""), ("revise", "s01_sh01", "")]


def test_fake_brain_revise_queue_then_default(make_project):
    project = Project.load(make_project())
    shot = project.shot("s01_sh01")
    brain = FakeBrain(revisions=[{"prompt": "custom wording", "rationale": "because"}])

    queued = brain.revise(project, shot, "keyframe", [])
    assert queued.prompt == "custom wording"
    assert queued.rationale == "because"

    defaulted = brain.revise(project, shot, "keyframe", [])  # queue exhausted
    assert defaulted.prompt == "retry 1"


def test_fake_brain_error_after_raises_on_and_after_that_call(make_project):
    project = Project.load(make_project())
    shot = project.shot("s01_sh01")
    take = TakeRecord(take_id="k001", shot_id=shot.id, outcome="ok", file="k001.png")
    err = BrainError("usage_limit", "quota exceeded")
    brain = FakeBrain(error=err, error_after=1)

    first = brain.review_keyframe(project, shot, take)  # call 0: ok
    assert first.verdict == "pass"

    with pytest.raises(BrainError) as exc_info:
        brain.review_keyframe(project, shot, take)  # call 1: raises
    assert exc_info.value.kind == "usage_limit"

    with pytest.raises(BrainError):
        brain.review_keyframe(project, shot, take)  # call 2: still raises

    assert len(brain.calls) == 3


def test_fake_brain_never_raises_when_error_after_not_given(make_project):
    project = Project.load(make_project())
    shot = project.shot("s01_sh01")
    take = TakeRecord(take_id="k001", shot_id=shot.id, outcome="ok", file="k001.png")
    brain = FakeBrain(error=BrainError("failed", "boom"))
    review = brain.review_keyframe(project, shot, take)
    assert review.verdict == "pass"
