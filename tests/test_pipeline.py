import pytest
import yaml
from filmkit.backends import Problem, TemplateInfo
from filmkit.backends.fake import FakeBackend
from filmkit.models import Status, TakeOverrides
from filmkit.pipeline import (
    PreflightError,
    ProjectInvalid,
    VideoTemplates,
    generate_keyframe_take,
    generate_video_take,
    prepare_keyframes,
    run_keyframes,
    run_videos,
)
from filmkit.project import Project
from filmkit.state import approve

quiet = lambda *a, **k: None


def _set_end_frame(root, shot_id, end_frame):
    shots = yaml.safe_load((root / "shots.yaml").read_text())
    for s in shots:
        if s["id"] == shot_id:
            s["end_frame"] = end_frame
    (root / "shots.yaml").write_text(yaml.safe_dump(shots, sort_keys=False))


def test_full_flow_with_chaining(make_project):
    root = make_project()
    p, b = Project.load(root), FakeBackend()
    s = run_keyframes(p, b, log=quiet)
    assert s.done == ["s01_sh01/k001", "s01_sh02/k001"]
    assert s.skipped == [("s02_sh01", "previous shot s01_sh02 has no approved video")]
    assert p.shot("s01_sh01").status is Status.keyframe_ready
    kf = p.read_take("s01_sh02", "k001")
    assert (kf.width, kf.height) == (480, 288)            # 320x192 * 1.5, snapped to 16
    assert len(kf.refs) == 3 and kf.prompt.startswith("flat 2D animation")
    approve(p, "s01_sh01", "k001"); approve(p, "s01_sh02", "k001")

    s = run_videos(p, b, log=quiet)
    assert s.done == ["s01_sh01/v001", "s01_sh02/v001"]
    rec = p.read_take("s01_sh02", "v001")
    assert rec.frames == 17 and rec.fps == 16 and rec.source_keyframe == "k001"
    assert rec.elapsed_s is not None and rec.models == ["fake-model"]
    assert p.last_frame("s01_sh02", "v001").exists()
    assert p.shot("s01_sh02").status is Status.video_ready
    approve(p, "s01_sh02", "v001")

    s = run_keyframes(p, b, log=quiet)                     # now the chained shot can proceed
    assert s.done == ["s02_sh01/k001"]
    chained = p.read_take("s02_sh01", "k001")
    assert chained.source == "chained"
    assert p.take_file("s02_sh01", "k001").read_bytes() == p.last_frame("s01_sh02", "v001").read_bytes()
    assert Project.load(root).shot("s02_sh01").status is Status.keyframe_ready


def test_failure_is_recorded_and_rerun_resumes(make_project):
    p = Project.load(make_project())
    s = run_keyframes(p, FakeBackend(fail_stems={"s01_sh02/k001"}), log=quiet)
    assert s.done == ["s01_sh01/k001"] and not s.ok
    assert s.failed[0][0] == "s01_sh02" and "injected failure" in s.failed[0][1]
    assert p.shot("s01_sh02").status is Status.planned
    assert p.read_take("s01_sh02", "k001").outcome == "failed"
    b2 = FakeBackend()
    s2 = run_keyframes(p, b2, log=quiet)
    assert s2.done == ["s01_sh02/k002"] and len(b2.calls) == 1


def test_multiple_takes_use_consecutive_seeds(make_project):
    p = Project.load(make_project())
    s = run_keyframes(p, FakeBackend(), shot_ids=["s01_sh01"], takes=3, seed=100, log=quiet)
    assert s.done == ["s01_sh01/k001", "s01_sh01/k002", "s01_sh01/k003"]
    assert [p.read_take("s01_sh01", t).seed for t in ("k001", "k002", "k003")] == [100, 101, 102]


def test_logs_when_snapped_frame_count_differs_from_requested(make_project):
    p = Project.load(make_project())
    run_keyframes(p, FakeBackend(), log=quiet)
    approve(p, "s01_sh01", "k001"); approve(p, "s01_sh02", "k001")
    logs = []
    run_videos(p, FakeBackend(), shot_ids=["s01_sh01"], log=logs.append)
    msgs = [m for m in logs if "requested" in m and "using" in m]
    assert msgs, logs
    assert "s01_sh01" in msgs[0] and "requested 16 frames" in msgs[0] and "using 17" in msgs[0]


def test_videos_skips_named_shot_without_approved_keyframe(make_project):
    p = Project.load(make_project())
    s = run_videos(p, FakeBackend(), shot_ids=["s01_sh01"], log=quiet)
    assert s.skipped == [("s01_sh01", "no approved keyframe")]


def test_invalid_project_blocks_generation(make_project):
    root = make_project()
    shots = yaml.safe_load((root / "shots.yaml").read_text())
    shots[0]["characters"] = ["ghost"]
    (root / "shots.yaml").write_text(yaml.safe_dump(shots, sort_keys=False))
    b = FakeBackend()
    with pytest.raises(ProjectInvalid) as e:
        run_keyframes(Project.load(root), b, log=quiet)
    assert "unknown character 'ghost'" in e.value.problems[0] and b.calls == []


def test_run_keyframes_unexpected_exception_is_recorded_and_batch_continues(make_project):
    class Explode(FakeBackend):
        def generate_image(self, job):
            if job.stem == "k001" and job.out_dir.parent.name == "s01_sh02":
                raise RuntimeError("boom")
            return super().generate_image(job)
    p = Project.load(make_project())
    s = run_keyframes(p, Explode(), log=quiet)
    assert s.done == ["s01_sh01/k001"]
    assert s.failed and s.failed[0][0] == "s01_sh02" and "RuntimeError: boom" in s.failed[0][1]
    rec = p.read_take("s01_sh02", "k001")
    assert rec.outcome == "failed" and "RuntimeError: boom" in rec.error
    # the batch kept going past the exploding shot: s02_sh01 (previous_shot chaining) was reached
    assert any(shot_id == "s02_sh01" for shot_id, _ in s.skipped)


def test_run_videos_unexpected_exception_is_recorded_and_batch_continues(make_project):
    p = Project.load(make_project())
    run_keyframes(p, FakeBackend(), log=quiet)
    approve(p, "s01_sh01", "k001"); approve(p, "s01_sh02", "k001")

    class Explode(FakeBackend):
        def generate_video(self, job):
            raise KeyError("boom")

    s = run_videos(p, Explode(), log=quiet)
    assert s.done == [] and s.failed
    assert all("KeyError" in reason for _, reason in s.failed)
    rec = p.read_take("s01_sh01", "v001")
    assert rec.outcome == "failed" and "KeyError" in rec.error


def test_preflight_problems_block_generation(make_project):
    class Broken(FakeBackend):
        def check(self, templates):
            return [Problem("missing model x.gguf -> put it in models/diffusion_models")]
    with pytest.raises(PreflightError) as e:
        run_keyframes(Project.load(make_project()), Broken(), log=quiet)
    assert "x.gguf" in e.value.problems[0]


def test_keyframe_template_must_be_image_kind(make_project):
    class WrongKind(FakeBackend):
        def template_info(self, template):
            return TemplateInfo(kind="video", max_refs=3, models=["m"],
                                frame_multiple=4, frame_offset=1, max_frames=121)
    with pytest.raises(PreflightError, match="expected 'image'"):
        run_keyframes(Project.load(make_project()), WrongKind(), log=quiet)


def test_video_template_must_be_video_kind(make_project):
    p = Project.load(make_project())
    run_keyframes(p, FakeBackend(), log=quiet)
    approve(p, "s01_sh01", "k001")

    class WrongKind(FakeBackend):
        def template_info(self, template):
            return TemplateInfo(kind="image", max_refs=0, models=["m"],
                                frame_multiple=4, frame_offset=1, max_frames=121)
    with pytest.raises(PreflightError, match="expected 'video'"):
        run_videos(p, WrongKind(), shot_ids=["s01_sh01"], log=quiet)


def test_video_template_must_have_a_start_image_slot(make_project):
    p = Project.load(make_project())
    run_keyframes(p, FakeBackend(), log=quiet)
    approve(p, "s01_sh01", "k001")

    class NoStartImage(FakeBackend):
        def template_info(self, template):
            return TemplateInfo(kind="video", max_refs=0, models=["m"], frame_multiple=4,
                                frame_offset=1, max_frames=121, has_start_image=False)
    with pytest.raises(PreflightError, match="start_image"):
        run_videos(p, NoStartImage(), shot_ids=["s01_sh01"], log=quiet)


# --- end_frame conditioning -------------------------------------------------

def test_run_videos_hold_end_frame_uses_end_frame_template_and_holds_keyframe(make_project):
    root = make_project()
    p = Project.load(root)
    run_keyframes(p, FakeBackend(), shot_ids=["s01_sh01"], log=quiet)
    approve(p, "s01_sh01", "k001")
    _set_end_frame(root, "s01_sh01", "hold")
    p = Project.load(root)
    b = FakeBackend()
    s = run_videos(p, b, shot_ids=["s01_sh01"], log=quiet)
    assert s.done == ["s01_sh01/v001"]

    job = b.calls[-1]
    assert job.template == p.film.end_frame_template == "wan22_flf_14b_lightning"
    assert job.end_image == p.take_file("s01_sh01", "k001")

    rec = p.read_take("s01_sh01", "v001")
    assert rec.end_keyframe == "k001"
    assert rec.template == p.film.end_frame_template


def test_run_videos_end_frame_take_id_uses_that_keyframe_as_end_image(make_project):
    root = make_project()
    p = Project.load(root)
    run_keyframes(p, FakeBackend(), shot_ids=["s01_sh01"], takes=2, log=quiet)   # k001, k002
    approve(p, "s01_sh01", "k001")
    _set_end_frame(root, "s01_sh01", "k002")
    p = Project.load(root)
    b = FakeBackend()
    run_videos(p, b, shot_ids=["s01_sh01"], log=quiet)

    job = b.calls[-1]
    assert job.template == p.film.end_frame_template
    assert job.end_image == p.take_file("s01_sh01", "k002")

    rec = p.read_take("s01_sh01", "v001")
    assert rec.end_keyframe == "k002"
    assert rec.template == p.film.end_frame_template


def test_run_videos_mixed_batch_uses_right_template_per_shot(make_project):
    root = make_project()
    p = Project.load(root)
    run_keyframes(p, FakeBackend(), log=quiet)
    approve(p, "s01_sh01", "k001"); approve(p, "s01_sh02", "k001")
    _set_end_frame(root, "s01_sh01", "hold")
    p = Project.load(root)
    b = FakeBackend()
    s = run_videos(p, b, log=quiet)
    assert sorted(s.done) == ["s01_sh01/v001", "s01_sh02/v001"]

    jobs = {job.out_dir.parent.name: job for job in b.calls}
    assert jobs["s01_sh01"].template == p.film.end_frame_template
    assert jobs["s01_sh01"].end_image is not None
    assert jobs["s01_sh02"].template == p.film.video_template
    assert jobs["s01_sh02"].end_image is None


def test_run_videos_shot_without_end_frame_is_unchanged(make_project):
    p = Project.load(make_project())
    run_keyframes(p, FakeBackend(), shot_ids=["s01_sh01"], log=quiet)
    approve(p, "s01_sh01", "k001")
    b = FakeBackend()
    run_videos(p, b, shot_ids=["s01_sh01"], log=quiet)

    job = b.calls[-1]
    assert job.end_image is None
    assert job.template == p.film.video_template

    rec = p.read_take("s01_sh01", "v001")
    assert rec.end_keyframe is None
    assert rec.template == p.film.video_template


def test_run_videos_log_line_mentions_end_frame(make_project):
    root = make_project()
    p = Project.load(root)
    run_keyframes(p, FakeBackend(), shot_ids=["s01_sh01"], log=quiet)
    approve(p, "s01_sh01", "k001")
    _set_end_frame(root, "s01_sh01", "hold")
    p = Project.load(root)
    logs = []
    run_videos(p, FakeBackend(), shot_ids=["s01_sh01"], log=logs.append)
    assert any("end frame: hold=k001" in m for m in logs), logs


def test_run_videos_preflight_error_when_end_frame_template_lacks_end_image_slot(make_project):
    root = make_project()
    p = Project.load(root)
    run_keyframes(p, FakeBackend(), shot_ids=["s01_sh01"], log=quiet)
    approve(p, "s01_sh01", "k001")
    _set_end_frame(root, "s01_sh01", "hold")
    p = Project.load(root)

    class NoEndImage(FakeBackend):
        def template_info(self, template):
            info = super().template_info(template)
            info.has_end_image = False
            return info

    with pytest.raises(PreflightError, match="has no end_image slot"):
        run_videos(p, NoEndImage(), shot_ids=["s01_sh01"], log=quiet)


# --- single-take generation functions with overrides ------------------------

def test_generate_keyframe_take_applies_prompt_override_and_records_revision(make_project):
    p = Project.load(make_project())
    b = FakeBackend()
    info = prepare_keyframes(p, b)
    rec = generate_keyframe_take(p, b, "s01_sh01", info=info, seed=1,
                                  overrides=TakeOverrides(prompt="X"), revision_of="k001",
                                  rationale="why", log=quiet)
    assert "X" in rec.prompt and "Mira looks out of the window" not in rec.prompt
    assert rec.overrides.prompt == "X"
    assert rec.revision_of == "k001"
    assert rec.rationale == "why"
    assert rec.outcome == "ok"
    assert p.shot("s01_sh01").status is Status.keyframe_ready


def test_generate_keyframe_take_failure_returns_failed_record_without_raising(make_project):
    p = Project.load(make_project())
    b = FakeBackend(fail_stems={"s01_sh01/k001"})
    info = prepare_keyframes(p, b)
    rec = generate_keyframe_take(p, b, "s01_sh01", info=info, seed=1, log=quiet)
    assert rec.outcome == "failed"
    assert p.shot("s01_sh01").status is Status.planned


def test_generate_video_take_overrides_duration_and_end_frame(make_project):
    p = Project.load(make_project())
    b = FakeBackend()
    run_keyframes(p, b, shot_ids=["s01_sh01"], log=quiet)
    approve(p, "s01_sh01", "k001")
    templates = VideoTemplates.prepare(p, b, need_plain=False, need_end_frame=True)
    rec = generate_video_take(p, b, "s01_sh01", templates=templates, seed=1,
                               overrides=TakeOverrides(duration=0.5, end_frame="hold"), log=quiet)
    job = b.calls[-1]
    assert job.frames == 9                                  # 8 requested, snapped to 4k+1
    assert job.template == p.film.end_frame_template
    assert job.end_image == p.take_file("s01_sh01", "k001")
    assert rec.end_keyframe == "k001"
    assert rec.outcome == "ok"


def test_generate_video_take_existing_end_frame_wins_over_override(make_project):
    root = make_project()
    p = Project.load(root)
    b = FakeBackend()
    run_keyframes(p, b, shot_ids=["s01_sh01"], takes=2, log=quiet)   # k001, k002
    approve(p, "s01_sh01", "k001")
    _set_end_frame(root, "s01_sh01", "k002")
    p = Project.load(root)
    templates = VideoTemplates.prepare(p, b, need_plain=False, need_end_frame=True)
    rec = generate_video_take(p, b, "s01_sh01", templates=templates, seed=1,
                               overrides=TakeOverrides(end_frame="hold"), log=quiet)
    job = b.calls[-1]
    assert job.end_image == p.take_file("s01_sh01", "k002")
    assert rec.end_keyframe == "k002"


def test_video_templates_prepare_only_checks_needed_templates(make_project):
    p = Project.load(make_project())
    b = FakeBackend()
    run_keyframes(p, b, shot_ids=["s01_sh01"], log=quiet)
    approve(p, "s01_sh01", "k001")

    class Recording(FakeBackend):
        def __init__(self):
            super().__init__()
            self.checked: list[list[str]] = []

        def check(self, templates):
            self.checked.append(list(templates))
            return super().check(templates)

    rb = Recording()
    VideoTemplates.prepare(p, rb, need_plain=False, need_end_frame=True)
    assert rb.checked == [[p.film.end_frame_template]]


def test_run_videos_logs_snapped_frame_count_once_per_shot_even_with_multiple_takes(make_project):
    p = Project.load(make_project())
    run_keyframes(p, FakeBackend(), shot_ids=["s01_sh01"], log=quiet)
    approve(p, "s01_sh01", "k001")
    logs = []
    run_videos(p, FakeBackend(), shot_ids=["s01_sh01"], takes=3, log=logs.append)
    msgs = [m for m in logs if "requested" in m and "using" in m]
    assert len(msgs) == 1, logs
