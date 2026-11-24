from types import SimpleNamespace

import yaml
from filmkit.backends.fake import FakeBackend
from filmkit.brain import finalize_review, write_review
from filmkit.brain.fake import FakeBrain
from filmkit.brain.runner import RunnerStats
from filmkit.director import DirectResult, ShotOutcome, direct_keyframes, direct_videos
from filmkit.pipeline import run_keyframes, run_videos
from filmkit.project import Project
from filmkit.report import shot_report, write_review_report
from filmkit.state import approve

quiet = lambda *a, **k: None


def _blocker(n=1, m=0, frames=None):
    problems = [{"severity": "blocker", "what": "dup", "frames": frames or []} for _ in range(n)]
    problems += [{"severity": "minor", "what": "smudge", "frames": []} for _ in range(m)]
    return {"verdict": "fail", "checks": {}, "problems": problems, "summary": ""}


def _set_brain(root, **kwargs):
    data = yaml.safe_load((root / "film.yaml").read_text())
    data.setdefault("brain", {}).update(kwargs)
    (root / "film.yaml").write_text(yaml.safe_dump(data, sort_keys=False))


def _mark_reviewed(p, shot_id, take_id, raw, kind="keyframe"):
    write_review(p, finalize_review(raw, shot_id=shot_id, take_id=take_id, kind=kind,
                                     model="fake", prompt_version=None, frames_shown=[]))


# --- shot_report ---------------------------------------------------------------

def test_shot_report_pass_for_first_take(make_project):
    root = make_project()
    p = Project.load(root)
    direct_keyframes(p, FakeBackend(), FakeBrain(), shot_ids=["s01_sh01"], seed=1, log=quiet)

    report = shot_report(p, "s01_sh01")
    assert report["flag"] == "pass"
    kf = report["kinds"]["keyframe"]
    assert kf["recommended"] == "k001" and kf["flag"] == "pass"
    assert [a.take_id for a in kf["attempts"]] == ["k001"]
    vid = report["kinds"]["video"]
    assert vid["attempts"] == [] and vid["recommended"] is None


def test_shot_report_needs_you_when_budget_exhausted(make_project):
    root = make_project()
    _set_brain(root, keyframe_takes=2)
    p = Project.load(root)
    brain = FakeBrain(reviews={"s01_sh01/keyframe": [_blocker(2), _blocker(1)]})
    direct_keyframes(p, FakeBackend(), brain, shot_ids=["s01_sh01"], seed=1, log=quiet)

    report = shot_report(p, "s01_sh01")
    kf = report["kinds"]["keyframe"]
    assert kf["flag"] == "needs_you" and kf["recommended"] == "k002"
    assert report["flag"] == "needs_you"


def test_shot_report_in_progress_when_budget_remains(make_project):
    root = make_project()
    p = Project.load(root)
    run_keyframes(p, FakeBackend(), shot_ids=["s01_sh01"], log=quiet)   # k001, unreviewed
    _mark_reviewed(p, "s01_sh01", "k001", _blocker(1))                 # fails review, budget (4) not used up

    report = shot_report(p, "s01_sh01")
    kf = report["kinds"]["keyframe"]
    assert kf["flag"] == "in_progress" and kf["recommended"] == "k001"


def test_shot_report_chained_shot_never_reads_as_in_progress(make_project):
    """A chained keyframe is generated once and never retried, so a failed one needs a
    human now — `in_progress` would promise a retake that will never come."""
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
    direct_keyframes(p, b, brain, shot_ids=["s02_sh01"], log=quiet)   # chained, fails review

    report = shot_report(p, "s02_sh01")
    assert p.shot("s02_sh01").start_from == "previous_shot"
    assert report["kinds"]["keyframe"]["flag"] == "needs_you"
    assert report["flag"] == "needs_you"


def test_shot_report_no_takes_yet(make_project):
    p = Project.load(make_project())
    report = shot_report(p, "s02_sh01")
    assert report["flag"] == "no takes yet"
    assert report["kinds"]["keyframe"]["attempts"] == []
    assert report["kinds"]["video"]["attempts"] == []


def test_shot_report_overall_flag_prefers_video_over_keyframe(make_project):
    root = make_project()
    _set_brain(root, video_takes=1)
    p = Project.load(root)
    b = FakeBackend()
    direct_keyframes(p, b, FakeBrain(), shot_ids=["s01_sh01"], seed=1, log=quiet)
    approve(p, "s01_sh01", "k001")
    brain = FakeBrain(reviews={"s01_sh01/video": [_blocker(1)]})
    direct_videos(p, b, brain, shot_ids=["s01_sh01"], seed=1, log=quiet)

    report = shot_report(p, "s01_sh01")
    # keyframe passed but video needs a human -> the shot as a whole needs a human
    assert report["kinds"]["keyframe"]["flag"] == "pass"
    assert report["flag"] == "needs_you"


# --- write_review_report ---------------------------------------------------------

def test_report_approve_line_only_for_passing_shot(make_project):
    root = make_project()
    p = Project.load(root)
    direct_keyframes(p, FakeBackend(), FakeBrain(), shot_ids=["s01_sh01"], seed=1, log=quiet)

    out = write_review_report(p)
    text = out.read_text()
    assert out == p.root / "export/review_report.md"
    assert "## s01_sh01 — pass" in text
    assert f"acs film approve -p {p.root} s01_sh01 k001" in text


def test_report_no_approve_line_for_needs_you_shot(make_project):
    root = make_project()
    _set_brain(root, keyframe_takes=1)
    p = Project.load(root)
    brain = FakeBrain(reviews={"s01_sh01/keyframe": [_blocker(1)]})
    direct_keyframes(p, FakeBackend(), brain, shot_ids=["s01_sh01"], seed=1, log=quiet)

    text = write_review_report(p).read_text()
    assert "## s01_sh01 — needs_you" in text
    assert "acs film approve" not in text


def test_report_shows_blocker_with_frame_timestamps(make_project):
    root = make_project()
    _set_brain(root, video_takes=1)
    p = Project.load(root)
    b = FakeBackend()
    run_keyframes(p, b, shot_ids=["s01_sh01"], log=quiet)
    approve(p, "s01_sh01", "k001")
    brain = FakeBrain(reviews={"s01_sh01/video": [_blocker(1, frames=["0.94s", "1.88s"])]})
    direct_videos(p, b, brain, shot_ids=["s01_sh01"], seed=1, log=quiet)

    text = write_review_report(p).read_text()
    assert "Recommended: v001" in text
    assert "[blocker] dup (0.94s, 1.88s)" in text


def test_report_tried_list_shows_wording_verdict_and_rationale(make_project):
    root = make_project()
    p = Project.load(root)
    brain = FakeBrain(
        reviews={"s01_sh01/keyframe": [_blocker(1)]},
        revisions=[{"prompt": "try wording B", "rationale": "different angle"}],
    )
    direct_keyframes(p, FakeBackend(), brain, shot_ids=["s01_sh01"], seed=1, log=quiet)

    text = write_review_report(p).read_text()
    assert "k001 → Mira looks out of the window. wide shot → fail → " in text
    assert "k002 → try wording B → pass → different angle" in text


def test_report_restructuring_note_for_duration_and_end_frame(make_project):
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
    direct_videos(p, b, brain, shot_ids=["s01_sh01"], seed=1, log=quiet)

    text = write_review_report(p).read_text()
    assert "v002 shortens the shot from 1 s to 0.5 s and holds the end frame; approving it updates shots.yaml" in text


def test_report_has_no_approve_line_for_a_video_made_from_another_keyframe(make_project):
    root = make_project()
    p = Project.load(root)
    b = FakeBackend()
    run_keyframes(p, b, shot_ids=["s01_sh01"], takes=2, log=quiet)   # k001, k002
    approve(p, "s01_sh01", "k001")
    run_videos(p, b, shot_ids=["s01_sh01"], log=quiet)               # v001, made from k001
    _mark_reviewed(p, "s01_sh01", "v001", {}, kind="video")          # v001 passes
    _mark_reviewed(p, "s01_sh01", "k002", {})
    approve(p, "s01_sh01", "k002")                                   # v001 is now stale

    text = write_review_report(p).read_text()
    assert "acs film approve -p " + str(p.root) + " s01_sh01 v001" not in text
    assert "Recommended: v001" not in text


def test_report_no_takes_yet_shot_has_no_action_line(make_project):
    p = Project.load(make_project())
    text = write_review_report(p).read_text()
    assert "## s02_sh01 — no takes yet" in text
    assert "Tom keeps walking" not in text


def test_report_run_summary_with_stopped_message_and_runner_stats(make_project):
    p = Project.load(make_project())
    result = DirectResult(takes_generated=3, reviews_made=2, retry_seconds=90.0, stopped="plan limit reached")
    stats = RunnerStats(calls=4, turns=9, seconds=12.5, input_tokens=100, output_tokens=50, cost_usd=0.03)

    text = write_review_report(p, result=result, runner_stats=stats).read_text()
    assert "## Run summary" in text
    assert "Takes generated: 3" in text
    assert "Reviews made: 2" in text
    assert "Retake minutes: 1.5" in text
    assert "plan limit reached" in text
    assert "4 call(s)" in text and "9 turn(s)" in text
    assert "12.5s" in text and "100" in text and "50" in text and "$0.03" in text


def test_report_run_summary_handles_none_runner_stats_fields(make_project):
    p = Project.load(make_project())
    result = DirectResult(takes_generated=0, reviews_made=0)
    stats = SimpleNamespace(calls=None, seconds=None, input_tokens=None, output_tokens=None, cost_usd=None)

    text = write_review_report(p, result=result, runner_stats=stats).read_text()
    assert "## Run summary" in text   # no crash with None fields


def test_report_no_result_omits_run_summary(make_project):
    p = Project.load(make_project())
    text = write_review_report(p).read_text()
    assert "Run summary" not in text
    assert "This run" not in text


def test_report_this_run_table_lists_every_outcome_with_its_reason(make_project):
    p = Project.load(make_project())
    result = DirectResult(outcomes=[
        ShotOutcome("s01_sh01", "video", "v001", "needs_you", "retry time cap reached"),
        ShotOutcome("s01_sh02", "keyframe", "k003", "pass", ""),
    ])

    text = write_review_report(p, result=result).read_text()
    assert "## This run" in text
    assert "| s01_sh01 | video | v001 | needs_you | retry time cap reached |" in text
    assert "| s01_sh02 | keyframe | k003 | pass |  |" in text


def test_report_this_run_table_survives_a_multiline_reason(make_project):
    p = Project.load(make_project())
    result = DirectResult(outcomes=[
        ShotOutcome("s01_sh01", "keyframe", None, "unreviewed", "review of k001:\n bad | value\n line 3"),
    ])

    text = write_review_report(p, result=result).read_text()
    row = next(line for line in text.splitlines() if line.startswith("| s01_sh01 "))
    assert row == "| s01_sh01 | keyframe | - | unreviewed | review of k001: bad \\| value line 3 |"


def test_report_shows_the_reason_the_director_stopped_trying(make_project):
    root = make_project()
    p = Project.load(root)
    brain = FakeBrain(reviews={"s01_sh01/keyframe": [_blocker(1)]},
                      revisions=[{"prompt": "", "rationale": "nothing to add"}])
    result = direct_keyframes(p, FakeBackend(), brain, shot_ids=["s01_sh01"], seed=1, log=quiet)

    text = write_review_report(p, result=result).read_text()
    assert "nothing new to try" in text


def test_report_shows_the_retry_time_cap_reason(make_project):
    root = make_project()
    _set_brain(root, max_retry_minutes=0)
    p = Project.load(root)
    b = FakeBackend()
    run_keyframes(p, b, shot_ids=["s01_sh01"], log=quiet)
    approve(p, "s01_sh01", "k001")
    brain = FakeBrain(reviews={"s01_sh01/video": [_blocker(1)]})
    result = direct_videos(p, b, brain, shot_ids=["s01_sh01"], seed=1, log=quiet)

    text = write_review_report(p, result=result).read_text()
    assert "retry time cap reached" in text


def test_report_restructuring_note_is_gone_once_the_take_is_approved(make_project):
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
    direct_videos(p, b, brain, shot_ids=["s01_sh01"], seed=1, log=quiet)
    approve(p, "s01_sh01", "v002")   # shots.yaml now already carries the take's shape

    text = write_review_report(p).read_text()
    assert "approving it updates shots.yaml" not in text


def test_report_is_idempotent(make_project):
    root = make_project()
    p = Project.load(root)
    direct_keyframes(p, FakeBackend(), FakeBrain(), shot_ids=["s01_sh01"], seed=1, log=quiet)

    first = write_review_report(p).read_text()
    second = write_review_report(p).read_text()
    assert first == second
