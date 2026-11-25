import time

import pytest
import yaml
from filmkit.backends.fake import FakeBackend
from filmkit.brain import Attempt, BrainError, finalize_review, read_review, write_review
from filmkit.brain.fake import FakeBrain
from filmkit.director import (
    attempts_for, direct_keyframes, direct_videos, recommend, recommended_approval, review_existing,
)
from filmkit.models import Status
from filmkit.pipeline import run_keyframes, run_videos
from filmkit.project import Project
from filmkit.state import approve

quiet = lambda *a, **k: None


def _blocker(n=1, m=0):
    problems = [{"severity": "blocker", "what": "dup", "frames": []} for _ in range(n)]
    problems += [{"severity": "minor", "what": "smudge", "frames": []} for _ in range(m)]
    return {"verdict": "fail", "checks": {}, "problems": problems, "summary": ""}


def _set_brain(root, **kwargs):
    data = yaml.safe_load((root / "film.yaml").read_text())
    data.setdefault("brain", {}).update(kwargs)
    (root / "film.yaml").write_text(yaml.safe_dump(data, sort_keys=False))


def _unchain(root, shot_id):
    shots = yaml.safe_load((root / "shots.yaml").read_text())
    for s in shots:
        if s["id"] == shot_id:
            s["start_from"] = "keyframe"
    (root / "shots.yaml").write_text(yaml.safe_dump(shots, sort_keys=False))


def _mark_reviewed(p, shot_id, take_id, kind="keyframe", raw=None):
    write_review(p, finalize_review(raw or {}, shot_id=shot_id, take_id=take_id, kind=kind,
                                     model="fake", prompt_version=None, frames_shown=[]))


# --- direct_keyframes: review / revise / retake within budget --------------

def test_first_take_passes_flags_pass_without_approving(make_project):
    root = make_project()
    p = Project.load(root)
    b = FakeBackend()
    brain = FakeBrain()
    result = direct_keyframes(p, b, brain, shot_ids=["s01_sh01"], seed=1, log=quiet)

    assert len(result.outcomes) == 1
    outcome = result.outcomes[0]
    assert outcome.flag == "pass" and outcome.recommended == "k001"
    assert result.takes_generated == 1 and result.reviews_made == 1
    assert p.shot("s01_sh01").status is Status.keyframe_ready
    assert p.shot("s01_sh01").approved.keyframe is None
    assert len(p.list_takes("s01_sh01", "keyframe")) == 1


def test_fail_then_revise_then_pass(make_project):
    root = make_project()
    p = Project.load(root)
    b = FakeBackend()
    brain = FakeBrain(
        reviews={"s01_sh01/keyframe": [_blocker(1)]},
        revisions=[{"prompt": "try wording B", "rationale": "different angle"}],
    )
    result = direct_keyframes(p, b, brain, shot_ids=["s01_sh01"], seed=1, log=quiet)

    outcome = result.outcomes[0]
    assert outcome.flag == "pass" and outcome.recommended == "k002"
    k002 = p.read_take("s01_sh01", "k002")
    assert k002.overrides.prompt == "try wording B"
    assert k002.revision_of == "k001"
    assert k002.rationale == "different angle"
    assert len([c for c in brain.calls if c[0] == "revise"]) == 1


def test_budget_exhausted_recommends_take_with_fewest_blockers(make_project):
    root = make_project()
    _set_brain(root, keyframe_takes=2)
    p = Project.load(root)
    b = FakeBackend()
    brain = FakeBrain(reviews={"s01_sh01/keyframe": [_blocker(2), _blocker(1)]})
    result = direct_keyframes(p, b, brain, shot_ids=["s01_sh01"], seed=1, log=quiet)

    outcome = result.outcomes[0]
    assert outcome.flag == "needs_you" and outcome.recommended == "k002"
    assert outcome.reason == "take budget used up"
    assert len(p.list_takes("s01_sh01", "keyframe")) == 2


def test_revision_clamped_to_nothing_stops_with_reason(make_project):
    root = make_project()
    p = Project.load(root)
    b = FakeBackend()
    brain = FakeBrain(
        reviews={"s01_sh01/keyframe": [_blocker(1)]},
        revisions=[{"prompt": "", "rationale": "nothing to add"}],
    )
    result = direct_keyframes(p, b, brain, shot_ids=["s01_sh01"], seed=1, log=quiet)

    outcome = result.outcomes[0]
    assert outcome.flag == "needs_you" and outcome.reason == "nothing new to try"
    assert outcome.recommended == "k001"
    assert len(p.list_takes("s01_sh01", "keyframe")) == 1


# --- direct_videos -----------------------------------------------------------

def test_video_revision_can_switch_to_end_frame_hold(make_project):
    root = make_project()
    _set_brain(root, min_duration_s=0.5)
    p = Project.load(root)
    b = FakeBackend()
    run_keyframes(p, b, shot_ids=["s01_sh01"], log=quiet)
    approve(p, "s01_sh01", "k001")

    brain = FakeBrain(
        reviews={"s01_sh01/video": [_blocker(1)]},
        revisions=[{"prompt": "p", "duration": 0.5, "end_frame": "hold", "rationale": "hold still"}],
    )
    result = direct_videos(p, b, brain, shot_ids=["s01_sh01"], seed=1, log=quiet)

    outcome = result.outcomes[0]
    assert outcome.flag == "pass" and outcome.recommended == "v002"
    v002 = p.read_take("s01_sh01", "v002")
    assert v002.frames == 9
    assert v002.template == p.film.end_frame_template
    assert v002.overrides.duration == 0.5
    assert v002.end_keyframe == "k001"


def test_retry_cap_limits_every_shot_to_its_first_take(make_project):
    root = make_project()
    _set_brain(root, max_retry_minutes=0)
    p = Project.load(root)
    b = FakeBackend()
    run_keyframes(p, b, log=quiet)
    approve(p, "s01_sh01", "k001")
    approve(p, "s01_sh02", "k001")

    brain = FakeBrain(reviews={"s01_sh01/video": [_blocker(1)], "s01_sh02/video": [_blocker(1)]})
    result = direct_videos(p, b, brain, shot_ids=["s01_sh01", "s01_sh02"], seed=1, log=quiet)

    for outcome in result.outcomes:
        assert outcome.flag == "needs_you" and outcome.reason == "retry time cap reached"
    assert len(p.list_takes("s01_sh01", "video")) == 1
    assert len(p.list_takes("s01_sh02", "video")) == 1


class _PipelineClock:
    """The pipeline's `time` module with a monotonic clock that only moves when a take says so."""

    def __init__(self):
        self.now = 1000.0

    def monotonic(self):
        return self.now

    def __getattr__(self, name):
        return getattr(time, name)


class SlowVideo(FakeBackend):
    """Each video take costs exactly 0.3 s on the pipeline's clock, so the run-wide retry-time cap is exercised
    deterministically (wall time on a slow CI runner never decides it)."""

    def __init__(self, clock):
        super().__init__()
        self.clock = clock

    def generate_video(self, job):
        self.clock.now += 0.3
        return super().generate_video(job)


def test_retry_seconds_accumulates_across_shots_and_trips_the_cap(make_project, monkeypatch):
    from filmkit import pipeline
    clock = _PipelineClock()
    monkeypatch.setattr(pipeline, "time", clock)
    root = make_project()
    _set_brain(root, max_retry_minutes=0.5 / 60, video_takes=5)
    p = Project.load(root)
    run_keyframes(p, FakeBackend(), log=quiet)
    approve(p, "s01_sh01", "k001")
    approve(p, "s01_sh02", "k001")

    b = SlowVideo(clock)
    brain = FakeBrain(reviews={"s01_sh01/video": [_blocker(1)], "s01_sh02/video": [_blocker(1), _blocker(1)]})
    result = direct_videos(p, b, brain, shot_ids=["s01_sh01", "s01_sh02"], seed=1, log=quiet)

    # shot1's one retake and shot2's one retake both count toward the same run-wide total,
    # which is what finally trips the cap on shot2's second retake.
    assert result.retry_seconds >= 0.5
    outcomes_by_shot = {o.shot_id: o for o in result.outcomes}
    assert outcomes_by_shot["s01_sh01"].flag == "pass"
    assert outcomes_by_shot["s01_sh02"].flag == "needs_you"
    assert outcomes_by_shot["s01_sh02"].reason == "retry time cap reached"
    assert len(p.list_takes("s01_sh01", "video")) == 2
    assert len(p.list_takes("s01_sh02", "video")) == 2


def test_videos_skip_named_shot_without_approved_keyframe(make_project):
    p = Project.load(make_project())
    b = FakeBackend()
    brain = FakeBrain()
    result = direct_videos(p, b, brain, shot_ids=["s01_sh01"], log=quiet)
    assert len(result.outcomes) == 1
    assert result.outcomes[0].flag == "skipped" and result.outcomes[0].reason == "no approved keyframe"


# --- brain-unavailable vs non-fatal brain errors ----------------------------

def test_brain_unavailable_stops_the_whole_run(make_project):
    root = make_project()
    _unchain(root, "s02_sh01")
    p = Project.load(root)
    b = FakeBackend()
    brain = FakeBrain(error_after=1, error=BrainError("usage_limit", "plan limit reached"))
    result = direct_keyframes(p, b, brain, shot_ids=["s01_sh01", "s01_sh02", "s02_sh01"], seed=1, log=quiet)

    assert result.stopped == "plan limit reached"
    assert len(result.outcomes) == 2
    assert result.outcomes[0].flag == "pass"
    assert result.outcomes[1].flag == "unreviewed" and result.outcomes[1].reason == "plan limit reached"
    assert p.read_take("s01_sh02", "k001").outcome == "ok"
    assert p.list_takes("s02_sh01", "keyframe") == []


class RaiseOnceBrain(FakeBrain):
    """Raises the given (non-fatal) BrainError on the first review_keyframe call only."""

    def __init__(self, error, **kw):
        super().__init__(**kw)
        self._pending = error

    def review_keyframe(self, project, shot, take):
        if self._pending is not None:
            self.calls.append(("review_keyframe", shot.id, take.take_id))
            err, self._pending = self._pending, None
            raise err
        return super().review_keyframe(project, shot, take)


def test_non_fatal_brain_error_does_not_stop_the_run(make_project):
    root = make_project()
    p = Project.load(root)
    b = FakeBackend()
    brain = RaiseOnceBrain(BrainError("invalid_reply", "bad json"))
    result = direct_keyframes(p, b, brain, shot_ids=["s01_sh01", "s01_sh02"], seed=1, log=quiet)

    assert result.stopped is None
    assert len(result.outcomes) == 2
    assert result.outcomes[0].flag == "unreviewed" and result.outcomes[0].reason == "bad json"
    assert result.outcomes[1].flag == "pass"
    assert len(p.list_takes("s01_sh01", "keyframe")) == 1   # no retake after a non-fatal review error


def test_failed_review_error_leaves_the_take_unreviewed_and_continues(make_project):
    """What `ClaudeBrain` raises when a take's media is unreadable: the shot is left
    unreviewed for a human, and the rest of the run still happens."""
    p = Project.load(make_project())
    brain = RaiseOnceBrain(BrainError("failed", "could not read k001.png"))
    result = direct_keyframes(p, FakeBackend(), brain, shot_ids=["s01_sh01", "s01_sh02"],
                              seed=1, log=quiet)

    assert result.stopped is None
    assert result.outcomes[0].flag == "unreviewed"
    assert result.outcomes[0].reason == "could not read k001.png"
    assert result.outcomes[1].flag == "pass"          # next shot still processed
    assert len(p.list_takes("s01_sh01", "keyframe")) == 1


class RaiseOnRevise(FakeBrain):
    """Raises the given BrainError on the first `revise` call only."""

    def __init__(self, error, **kw):
        super().__init__(**kw)
        self._pending = error

    def revise(self, project, shot, kind, attempts):
        if self._pending is not None:
            take_id = attempts[-1].take_id if attempts else ""
            self.calls.append(("revise", shot.id, take_id))
            err, self._pending = self._pending, None
            raise err
        return super().revise(project, shot, kind, attempts)


def test_revise_brain_unavailable_stops_the_whole_run(make_project):
    root = make_project()
    p = Project.load(root)
    b = FakeBackend()
    brain = RaiseOnRevise(BrainError("usage_limit", "plan limit reached"),
                           reviews={"s01_sh01/keyframe": [_blocker(1)]})
    result = direct_keyframes(p, b, brain, shot_ids=["s01_sh01", "s01_sh02"], seed=1, log=quiet)

    assert result.stopped == "plan limit reached"
    assert len(result.outcomes) == 1
    outcome = result.outcomes[0]
    assert outcome.flag == "needs_you"
    assert outcome.reason == "could not get a revision: plan limit reached"
    assert outcome.recommended == "k001"
    assert len(p.list_takes("s01_sh01", "keyframe")) == 1   # no retake was attempted


def test_revise_non_fatal_brain_error_keeps_needs_you_and_continues(make_project):
    root = make_project()
    p = Project.load(root)
    b = FakeBackend()
    brain = RaiseOnRevise(BrainError("failed", "could not parse"),
                           reviews={"s01_sh01/keyframe": [_blocker(1)]})
    result = direct_keyframes(p, b, brain, shot_ids=["s01_sh01", "s01_sh02"], seed=1, log=quiet)

    assert result.stopped is None
    assert len(result.outcomes) == 2
    outcome = result.outcomes[0]
    assert outcome.flag == "needs_you" and outcome.reason == "could not get a revision: could not parse"
    assert result.outcomes[1].flag == "pass"                # second shot still processed


# --- resume after interruption ----------------------------------------------

class InterruptOnSecondTake(FakeBackend):
    """Generates the shot's 1st keyframe take normally, then raises KeyboardInterrupt
    while generating its 2nd — simulating the process being killed mid-take."""

    def __init__(self, boom_stem):
        super().__init__()
        self.boom_stem = boom_stem

    def generate_image(self, job):
        if f"{job.out_dir.parent.name}/{job.stem}" == self.boom_stem:
            raise KeyboardInterrupt()
        return super().generate_image(job)


def test_resume_after_interruption_does_not_duplicate_takes(make_project):
    root = make_project()
    p = Project.load(root)
    brain = FakeBrain(reviews={"s01_sh01/keyframe": [_blocker(1)]})
    interrupting = InterruptOnSecondTake(boom_stem="s01_sh01/k002")
    with pytest.raises(KeyboardInterrupt):
        direct_keyframes(p, interrupting, brain, shot_ids=["s01_sh01"], seed=1, log=quiet)

    # k001 was generated and reviewed (a blocker fail) before the interrupt hit k002's generation.
    assert p.read_take("s01_sh01", "k001").outcome == "ok"
    review_before = read_review(p, "s01_sh01", "k001")
    assert review_before is not None and review_before.verdict == "fail"
    assert [c for c in brain.calls if c[0] == "review_keyframe"] == [("review_keyframe", "s01_sh01", "k001")]

    p2 = Project.load(root)
    result = direct_keyframes(p2, FakeBackend(), brain, shot_ids=["s01_sh01"], seed=1, log=quiet)

    # k001's review is not repeated (a repeated "revise" call for the same last attempt is by
    # design — nothing about a Revision is persisted, so a resumed retake always asks fresh).
    reviews = [c for c in brain.calls if c[0].startswith("review")]
    assert len(reviews) == len(set(reviews))
    assert read_review(p2, "s01_sh01", "k001") == review_before

    assert result.outcomes[0].flag == "pass" and result.outcomes[0].recommended == "k002"
    assert [t.take_id for t in p2.list_takes("s01_sh01", "keyframe")] == ["k001", "k002"]
    assert len(p2.list_takes("s01_sh01", "keyframe")) <= p2.film.brain.keyframe_takes


def test_resume_via_default_targets_reviews_dangling_take_and_continues(make_project):
    root = make_project()
    _unchain(root, "s02_sh01")
    p = Project.load(root)
    b = FakeBackend()
    brain1 = FakeBrain(error_after=1, error=BrainError("usage_limit", "plan limit reached"))
    result1 = direct_keyframes(p, b, brain1, seed=1, log=quiet)   # shot_ids=None

    assert result1.stopped == "plan limit reached"
    assert len(result1.outcomes) == 2
    assert p.shot("s01_sh02").status is Status.keyframe_ready     # take generated, not reviewed
    assert read_review(p, "s01_sh02", "k001") is None
    assert p.list_takes("s02_sh01", "keyframe") == []              # third shot never reached

    p2 = Project.load(root)
    brain2 = FakeBrain()
    result2 = direct_keyframes(p2, FakeBackend(), brain2, seed=1, log=quiet)   # shot_ids=None again

    outcomes_by_shot = {o.shot_id: o for o in result2.outcomes}
    assert set(outcomes_by_shot) == {"s01_sh01", "s01_sh02", "s02_sh01"}
    assert outcomes_by_shot["s01_sh01"].flag == "pass"    # already-passing shot: idempotent, no new take
    assert outcomes_by_shot["s01_sh02"].flag == "pass"    # dangling take reviewed, not regenerated
    assert outcomes_by_shot["s02_sh01"].flag == "pass"    # third shot now processed
    assert len(p2.list_takes("s01_sh01", "keyframe")) == 1
    assert len(p2.list_takes("s01_sh02", "keyframe")) == 1
    assert len(p2.list_takes("s02_sh01", "keyframe")) == 1
    assert read_review(p2, "s01_sh02", "k001") is not None


# --- chained shots -----------------------------------------------------------

def test_chained_shot_is_reviewed_once_and_never_retried_even_on_fail(make_project):
    root = make_project()
    p = Project.load(root)
    b = FakeBackend()
    run_keyframes(p, b, log=quiet)
    approve(p, "s01_sh01", "k001")
    approve(p, "s01_sh02", "k001")
    run_videos(p, b, log=quiet)
    approve(p, "s01_sh01", "v001")
    approve(p, "s01_sh02", "v001")

    brain = FakeBrain(reviews={"s02_sh01/keyframe": [_blocker(1)]})
    result = direct_keyframes(p, b, brain, shot_ids=["s02_sh01"], log=quiet)

    outcome = result.outcomes[0]
    assert outcome.flag == "needs_you"
    assert len(p.list_takes("s02_sh01", "keyframe")) == 1
    assert not any(c[0] == "revise" for c in brain.calls)


def test_chained_shot_skipped_when_previous_shot_has_no_approved_video(make_project):
    p = Project.load(make_project())
    brain = FakeBrain()
    result = direct_keyframes(p, FakeBackend(), brain, shot_ids=["s02_sh01"], log=quiet)
    outcome = result.outcomes[0]
    assert outcome.flag == "skipped"
    assert "s01_sh02" in outcome.reason


def test_chained_shot_resume_does_not_rechain_or_rereview(make_project):
    root = make_project()
    p = Project.load(root)
    b = FakeBackend()
    run_keyframes(p, b, log=quiet)
    approve(p, "s01_sh01", "k001")
    approve(p, "s01_sh02", "k001")
    run_videos(p, b, log=quiet)
    approve(p, "s01_sh01", "v001")
    approve(p, "s01_sh02", "v001")

    brain = FakeBrain()
    direct_keyframes(p, b, brain, shot_ids=["s02_sh01"], log=quiet)
    result = direct_keyframes(p, b, brain, shot_ids=["s02_sh01"], log=quiet)

    assert result.outcomes[0].flag == "pass" and result.outcomes[0].recommended == "k001"
    assert len(p.list_takes("s02_sh01", "keyframe")) == 1
    assert [c for c in brain.calls if c[1] == "s02_sh01"] == [("review_keyframe", "s02_sh01", "k001")]


# --- review_existing ----------------------------------------------------------

def test_review_existing_default_targets_latest_ok_take_without_review(make_project):
    root = make_project()
    p = Project.load(root)
    b = FakeBackend()
    run_keyframes(p, b, shot_ids=["s01_sh01"], takes=2, log=quiet)   # k001, k002
    _mark_reviewed(p, "s01_sh01", "k001")

    brain = FakeBrain()
    result = review_existing(p, brain, shot_ids=["s01_sh01"], log=quiet)

    assert brain.calls == [("review_keyframe", "s01_sh01", "k002")]
    assert result.outcomes[0].recommended == "k002" and result.outcomes[0].flag == "pass"


def test_review_existing_default_skips_shot_with_nothing_new_to_review(make_project):
    root = make_project()
    p = Project.load(root)
    b = FakeBackend()
    run_keyframes(p, b, shot_ids=["s01_sh01"], log=quiet)
    _mark_reviewed(p, "s01_sh01", "k001")

    brain = FakeBrain()
    result = review_existing(p, brain, shot_ids=["s01_sh01"], log=quiet)

    assert brain.calls == []
    assert result.outcomes == []


def test_review_existing_all_takes_reviews_every_unreviewed_take(make_project):
    root = make_project()
    p = Project.load(root)
    b = FakeBackend()
    run_keyframes(p, b, shot_ids=["s01_sh01"], takes=2, log=quiet)   # k001, k002, both unreviewed

    brain = FakeBrain()
    review_existing(p, brain, shot_ids=["s01_sh01"], all_takes=True, log=quiet)

    assert read_review(p, "s01_sh01", "k001") is not None
    assert read_review(p, "s01_sh01", "k002") is not None
    assert len(brain.calls) == 2


def test_review_existing_force_re_reviews_even_with_existing_review(make_project):
    root = make_project()
    p = Project.load(root)
    b = FakeBackend()
    run_keyframes(p, b, shot_ids=["s01_sh01"], log=quiet)
    _mark_reviewed(p, "s01_sh01", "k001")

    brain = FakeBrain()
    result = review_existing(p, brain, shot_ids=["s01_sh01"], force=True, log=quiet)

    assert brain.calls == [("review_keyframe", "s01_sh01", "k001")]
    assert result.outcomes[0].recommended == "k001" and result.outcomes[0].flag == "pass"


def test_review_existing_kind_filters_to_one_kind(make_project):
    root = make_project()
    p = Project.load(root)
    b = FakeBackend()
    run_keyframes(p, b, shot_ids=["s01_sh01"], log=quiet)
    approve(p, "s01_sh01", "k001")
    run_videos(p, b, shot_ids=["s01_sh01"], log=quiet)               # v001, unreviewed

    brain = FakeBrain()
    review_existing(p, brain, shot_ids=["s01_sh01"], kind="video", log=quiet)

    assert read_review(p, "s01_sh01", "v001") is not None
    assert read_review(p, "s01_sh01", "k001") is None


def test_review_existing_continues_with_other_kind_after_non_fatal_error(make_project):
    root = make_project()
    p = Project.load(root)
    b = FakeBackend()
    run_keyframes(p, b, shot_ids=["s01_sh01"], log=quiet)
    approve(p, "s01_sh01", "k001")
    run_videos(p, b, shot_ids=["s01_sh01"], log=quiet)   # k001 and v001 both unreviewed

    brain = RaiseOnceBrain(BrainError("invalid_reply", "bad json"))
    result = review_existing(p, brain, shot_ids=["s01_sh01"], log=quiet)

    outcomes_by_kind = {o.kind: o for o in result.outcomes}
    assert outcomes_by_kind["keyframe"].flag == "unreviewed" and outcomes_by_kind["keyframe"].reason == "bad json"
    assert outcomes_by_kind["video"].flag == "pass"          # the shot's other kind still got reviewed
    assert read_review(p, "s01_sh01", "v001") is not None
    assert read_review(p, "s01_sh01", "k001") is None


# --- attempts_for -------------------------------------------------------------

def _video_under_stale_keyframe(p, b):
    """v001 passes under k001, then the human approves k002 instead: v001 is now stale."""
    run_keyframes(p, b, shot_ids=["s01_sh01"], takes=2, log=quiet)   # k001, k002
    approve(p, "s01_sh01", "k001")
    run_videos(p, b, shot_ids=["s01_sh01"], log=quiet)               # v001, made from k001
    _mark_reviewed(p, "s01_sh01", "v001", kind="video")              # v001 passes
    _mark_reviewed(p, "s01_sh01", "k002")
    approve(p, "s01_sh01", "k002")


def test_attempts_for_video_ignores_takes_made_from_another_keyframe(make_project):
    p = Project.load(make_project())
    _video_under_stale_keyframe(p, FakeBackend())

    assert attempts_for(p, "s01_sh01", "video") == []


def test_attempts_for_video_is_empty_without_an_approved_keyframe(make_project):
    p = Project.load(make_project())
    b = FakeBackend()
    run_keyframes(p, b, shot_ids=["s01_sh01"], log=quiet)
    approve(p, "s01_sh01", "k001")
    run_videos(p, b, shot_ids=["s01_sh01"], log=quiet)
    p.update_shot("s01_sh01", lambda s: setattr(s.approved, "keyframe", None))

    assert attempts_for(p, "s01_sh01", "video") == []


def test_recommended_approval_ignores_a_video_made_from_another_keyframe(make_project):
    p = Project.load(make_project())
    _video_under_stale_keyframe(p, FakeBackend())

    assert recommended_approval(p, p.shot("s01_sh01")) is None


def test_direct_videos_retakes_instead_of_passing_a_stale_video(make_project):
    p = Project.load(make_project())
    b = FakeBackend()
    _video_under_stale_keyframe(p, b)

    result = direct_videos(p, b, FakeBrain(), shot_ids=["s01_sh01"], seed=1, log=quiet)

    outcome = result.outcomes[0]
    assert outcome.flag == "pass" and outcome.recommended == "v002"
    assert result.takes_generated == 1
    assert p.read_take("s01_sh01", "v002").source_keyframe == "k002"


def test_attempts_for_returns_ok_takes_in_order_with_wording(make_project):
    root = make_project()
    p = Project.load(root)
    b = FakeBackend(fail_stems={"s01_sh01/k002"})
    run_keyframes(p, b, shot_ids=["s01_sh01"], takes=3, log=quiet)   # k001 ok, k002 failed, k003 ok

    attempts = attempts_for(p, "s01_sh01", "keyframe")
    assert [a.take_id for a in attempts] == ["k001", "k003"]
    assert attempts[0].prompt == "Mira looks out of the window. wide shot"
    assert all(a.review is None for a in attempts)


# --- recommend (unit) ---------------------------------------------------------

def _attempt_with_review(take_id, n_blockers=0, n_minors=0):
    raw = _blocker(n_blockers, n_minors) if (n_blockers or n_minors) else {}
    review = finalize_review(raw, shot_id="s", take_id=take_id, kind="keyframe",
                              model=None, prompt_version=None, frames_shown=[])
    return Attempt(take_id=take_id, prompt="p", overrides=None, review=review)


def test_recommend_no_ok_takes_returns_none_and_needs_you():
    assert recommend([]) == (None, "needs_you")


def test_recommend_no_reviews_returns_unreviewed():
    a = Attempt(take_id="k001", prompt="p", overrides=None, review=None)
    assert recommend([a]) == ("k001", "unreviewed")


def test_recommend_latest_passing_take_wins():
    a1 = _attempt_with_review("k001", n_blockers=1)
    a2 = _attempt_with_review("k002")
    assert recommend([a1, a2]) == ("k002", "pass")


def test_recommend_prefers_fewest_blockers_then_latest_on_tie():
    a1 = _attempt_with_review("k001", n_blockers=2)
    a2 = _attempt_with_review("k002", n_blockers=1)
    a3 = _attempt_with_review("k003", n_blockers=1)
    assert recommend([a1, a2, a3]) == ("k003", "needs_you")


def test_recommend_unreviewed_latest_take_beats_an_older_failed_review():
    """The newest take is the one a human would look at; an older reviewed take does
    not make it look like the run has a verdict it doesn't have."""
    a1 = _attempt_with_review("k001", n_blockers=1)
    a2 = Attempt(take_id="k002", prompt="p", overrides=None, review=None)
    assert recommend([a1, a2]) == ("k002", "unreviewed")


def test_recommend_passing_take_still_wins_over_an_unreviewed_latest():
    a1 = _attempt_with_review("k001")
    a2 = Attempt(take_id="k002", prompt="p", overrides=None, review=None)
    assert recommend([a1, a2]) == ("k001", "pass")


def test_recommend_fewer_minors_breaks_blocker_tie():
    a1 = _attempt_with_review("k001", n_blockers=1, n_minors=3)
    a2 = _attempt_with_review("k002", n_blockers=1, n_minors=1)
    assert recommend([a1, a2]) == ("k002", "needs_you")


# --- recommended_approval (unit) -----------------------------------------------

def test_recommended_approval_none_with_no_attempts(make_project):
    p = Project.load(make_project())
    assert recommended_approval(p, p.shot("s01_sh01")) is None


def test_recommended_approval_none_when_unreviewed(make_project):
    root = make_project()
    p = Project.load(root)
    run_keyframes(p, FakeBackend(), shot_ids=["s01_sh01"], log=quiet)
    assert recommended_approval(p, p.shot("s01_sh01")) is None


def test_recommended_approval_returns_passing_keyframe(make_project):
    root = make_project()
    p = Project.load(root)
    run_keyframes(p, FakeBackend(), shot_ids=["s01_sh01"], log=quiet)
    _mark_reviewed(p, "s01_sh01", "k001")
    assert recommended_approval(p, p.shot("s01_sh01")) == ("keyframe", "k001")


def test_recommended_approval_none_once_the_passing_keyframe_is_approved(make_project):
    root = make_project()
    p = Project.load(root)
    run_keyframes(p, FakeBackend(), shot_ids=["s01_sh01"], log=quiet)
    _mark_reviewed(p, "s01_sh01", "k001")
    approve(p, "s01_sh01", "k001")
    assert recommended_approval(p, p.shot("s01_sh01")) is None


def test_recommended_approval_never_overrides_an_approved_keyframe(make_project):
    """A human's keyframe choice is final: a newer passing keyframe never supersedes it."""
    root = make_project()
    p = Project.load(root)
    b = FakeBackend()
    run_keyframes(p, b, shot_ids=["s01_sh01"], takes=2, log=quiet)   # k001, k002
    _mark_reviewed(p, "s01_sh01", "k001", raw=_blocker(1))            # director: k001 fails
    _mark_reviewed(p, "s01_sh01", "k002")                             # director: k002 passes
    approve(p, "s01_sh01", "k001")                                    # human picks k001 anyway

    pick = recommended_approval(p, p.shot("s01_sh01"))
    assert pick != ("keyframe", "k002")
    assert pick is None                                               # no video takes exist yet


def test_recommended_approval_none_once_the_video_is_approved(make_project):
    root = make_project()
    p = Project.load(root)
    b = FakeBackend()
    run_keyframes(p, b, shot_ids=["s01_sh01"], takes=2, log=quiet)
    _mark_reviewed(p, "s01_sh01", "k001", raw=_blocker(1))
    _mark_reviewed(p, "s01_sh01", "k002")
    approve(p, "s01_sh01", "k001")
    run_videos(p, b, shot_ids=["s01_sh01"], log=quiet)                # v001 from k001
    _mark_reviewed(p, "s01_sh01", "v001", kind="video")
    approve(p, "s01_sh01", "v001")

    assert recommended_approval(p, p.shot("s01_sh01")) is None


def test_recommended_approval_prefers_video_once_keyframe_is_approved(make_project):
    root = make_project()
    p = Project.load(root)
    b = FakeBackend()
    run_keyframes(p, b, shot_ids=["s01_sh01"], log=quiet)
    _mark_reviewed(p, "s01_sh01", "k001")
    approve(p, "s01_sh01", "k001")
    run_videos(p, b, shot_ids=["s01_sh01"], log=quiet)
    _mark_reviewed(p, "s01_sh01", "v001", kind="video")
    assert recommended_approval(p, p.shot("s01_sh01")) == ("video", "v001")


def test_recommended_approval_none_when_video_not_yet_passing(make_project):
    root = make_project()
    p = Project.load(root)
    b = FakeBackend()
    run_keyframes(p, b, shot_ids=["s01_sh01"], log=quiet)
    _mark_reviewed(p, "s01_sh01", "k001")
    approve(p, "s01_sh01", "k001")
    run_videos(p, b, shot_ids=["s01_sh01"], log=quiet)   # v001, left unreviewed
    assert recommended_approval(p, p.shot("s01_sh01")) is None


# --- freshness ------------------------------------------------------------------

def _edit_shot(root, shot_id, **fields):
    shots = yaml.safe_load((root / "shots.yaml").read_text())
    for s in shots:
        if s["id"] == shot_id:
            s.update(fields)
    (root / "shots.yaml").write_text(yaml.safe_dump(shots, sort_keys=False))


def test_stale_keyframe_shot_is_targeted(make_project):
    from .conftest import approve_videos
    root = make_project()
    approve_videos(root)
    _edit_shot(root, "s01_sh01", action="Mira waves from the window")
    p = Project.load(root)

    result = direct_keyframes(p, FakeBackend(), FakeBrain(), seed=1, log=quiet)

    assert [o.shot_id for o in result.outcomes] == ["s01_sh01"]
    assert result.outcomes[0].flag == "pass" and result.outcomes[0].recommended == "k002"
    assert p.shot("s01_sh01").approved.keyframe == "k001"          # the old approval stays until you approve


def test_stale_shot_gets_a_fresh_budget(make_project):
    root = make_project()
    _set_brain(root, keyframe_takes=2)
    p = Project.load(root)
    b = FakeBackend()
    run_keyframes(p, b, shot_ids=["s01_sh01"], takes=2, log=quiet)   # k001, k002: the budget is full
    approve(p, "s01_sh01", "k001")
    _edit_shot(root, "s01_sh01", action="Mira waves from the window")
    p = Project.load(root)

    result = direct_keyframes(p, b, FakeBrain(), seed=1, log=quiet)

    outcome = next(o for o in result.outcomes if o.shot_id == "s01_sh01")
    assert result.takes_generated >= 1
    assert outcome.flag == "pass" and outcome.recommended == "k003"
    assert [a.take_id for a in attempts_for(p, "s01_sh01", "keyframe")] == ["k003"]


def test_recommended_approval_replaces_stale_keyframe(make_project):
    root = make_project()
    p = Project.load(root)
    b = FakeBackend()
    run_keyframes(p, b, shot_ids=["s01_sh01"], log=quiet)
    _mark_reviewed(p, "s01_sh01", "k001")
    approve(p, "s01_sh01", "k001")
    assert recommended_approval(p, p.shot("s01_sh01")) is None
    _edit_shot(root, "s01_sh01", action="Mira waves from the window")
    p = Project.load(root)
    assert recommended_approval(p, p.shot("s01_sh01")) is None      # the passing k001 is stale now

    run_keyframes(p, b, shot_ids=["s01_sh01"], log=quiet)            # k002, made for the new action
    _mark_reviewed(p, "s01_sh01", "k002")
    p = Project.load(root)
    assert recommended_approval(p, p.shot("s01_sh01")) == ("keyframe", "k002")


def test_stale_video_targeted_only_after_keyframe_fresh(make_project):
    from .conftest import approve_videos
    root = make_project()
    approve_videos(root)
    _edit_shot(root, "s01_sh01", action="Mira waves from the window")   # keyframe stale, so its video too
    _edit_shot(root, "s01_sh02", duration=2)                             # only the video is stale
    p = Project.load(root)
    b = FakeBackend()

    result = direct_videos(p, b, FakeBrain(), seed=1, log=quiet)
    assert [o.shot_id for o in result.outcomes] == ["s01_sh02"]
    assert result.outcomes[0].flag == "pass" and result.outcomes[0].recommended == "v002"
    p = Project.load(root)
    assert recommended_approval(p, p.shot("s01_sh02")) == ("video", "v002")
    assert recommended_approval(p, p.shot("s01_sh01")) is None        # no fresh keyframe take yet

    direct_keyframes(p, b, FakeBrain(), seed=1, log=quiet)
    p = Project.load(root)
    assert recommended_approval(p, p.shot("s01_sh01")) == ("keyframe", "k002")
    approve(p, "s01_sh01", "k002")
    result = direct_videos(Project.load(root), b, FakeBrain(), seed=1, log=quiet)
    assert [o.shot_id for o in result.outcomes] == ["s01_sh01", "s01_sh02"]
