import pytest
from filmkit.models import Status, TakeRecord
from filmkit.project import Project, ProjectError
from filmkit.state import approve, mark_keyframe_ready, mark_video_ready

SHOT = "s01_sh01"


def _ok_take(p, take_id, **kw):
    d = p.take_dir(SHOT, "keyframe" if take_id[0] == "k" else "video")
    ext = "png" if take_id[0] == "k" else "mp4"
    (d / f"{take_id}.{ext}").write_bytes(b"x")
    p.write_take(TakeRecord(take_id=take_id, shot_id=SHOT, outcome="ok", file=f"{take_id}.{ext}", **kw))


def test_full_forward_path(make_project):
    root = make_project()
    p = Project.load(root)
    _ok_take(p, "k001")
    mark_keyframe_ready(p, SHOT)
    assert p.shot(SHOT).status is Status.keyframe_ready
    approve(p, SHOT, "k001")
    assert p.shot(SHOT).status is Status.keyframe_approved
    _ok_take(p, "v001", source_keyframe="k001")
    mark_video_ready(p, SHOT)
    approve(p, SHOT, "v001")
    s = Project.load(root).shot(SHOT)   # persisted
    assert s.status is Status.approved
    assert (s.approved.keyframe, s.approved.video) == ("k001", "v001")


def test_mark_ready_never_regresses(make_project):
    p = Project.load(make_project())
    _ok_take(p, "k001"); approve(p, SHOT, "k001")
    mark_keyframe_ready(p, SHOT)
    assert p.shot(SHOT).status is Status.keyframe_approved


def test_reapproving_other_keyframe_resets_video(make_project):
    p = Project.load(make_project())
    _ok_take(p, "k001"); _ok_take(p, "k002")
    approve(p, SHOT, "k001")
    _ok_take(p, "v001", source_keyframe="k001"); approve(p, SHOT, "v001")
    approve(p, SHOT, "k002")
    s = p.shot(SHOT)
    assert s.status is Status.keyframe_approved
    assert s.approved.keyframe == "k002" and s.approved.video is None


def test_reapproving_same_keyframe_keeps_video(make_project):
    p = Project.load(make_project())
    _ok_take(p, "k001"); approve(p, SHOT, "k001")
    _ok_take(p, "v001", source_keyframe="k001"); approve(p, SHOT, "v001")
    approve(p, SHOT, "k001")
    assert p.shot(SHOT).status is Status.approved


def test_reapproving_same_keyframe_at_video_ready_leaves_status_unchanged(make_project):
    p = Project.load(make_project())
    _ok_take(p, "k001"); approve(p, SHOT, "k001")
    _ok_take(p, "v001", source_keyframe="k001")
    mark_video_ready(p, SHOT)
    assert p.shot(SHOT).status is Status.video_ready
    approve(p, SHOT, "k001")                     # re-approving the already-approved keyframe
    assert p.shot(SHOT).status is Status.video_ready
    assert p.shot(SHOT).approved.video is None    # not approved yet


def test_approving_different_keyframe_at_video_ready_resets_to_keyframe_approved(make_project):
    p = Project.load(make_project())
    _ok_take(p, "k001"); _ok_take(p, "k002")
    approve(p, SHOT, "k001")
    _ok_take(p, "v001", source_keyframe="k001")
    mark_video_ready(p, SHOT)
    assert p.shot(SHOT).status is Status.video_ready
    approve(p, SHOT, "k002")
    s = p.shot(SHOT)
    assert s.status is Status.keyframe_approved
    assert s.approved.keyframe == "k002" and s.approved.video is None


def test_approve_rejections(make_project):
    p = Project.load(make_project())
    with pytest.raises(ProjectError, match="no take"):
        approve(p, SHOT, "k007")
    p.write_take(TakeRecord(take_id="k001", shot_id=SHOT, outcome="failed", error="e"))
    with pytest.raises(ProjectError, match="failed take"):
        approve(p, SHOT, "k001")
    _ok_take(p, "v001", source_keyframe="k002")
    with pytest.raises(ProjectError, match="approve a keyframe first"):
        approve(p, SHOT, "v001")
    _ok_take(p, "k002"); _ok_take(p, "k003"); approve(p, SHOT, "k003")
    with pytest.raises(ProjectError, match="made from keyframe k002"):
        approve(p, SHOT, "v001")


def test_approve_refuses_a_take_whose_media_file_is_missing(make_project):
    p = Project.load(make_project())
    _ok_take(p, "k001")
    (p.take_dir(SHOT, "keyframe") / "k001.png").unlink()   # e.g. deleted by hand, disk cleanup, ...
    with pytest.raises(ProjectError, match="media file is missing"):
        approve(p, SHOT, "k001")


def test_approving_video_with_overrides_updates_duration_and_end_frame(make_project):
    """Approving v002 with overrides.duration=2, overrides.end_frame="hold" on a 4-second shot."""
    root = make_project()
    p = Project.load(root)

    # Create a 4-second shot by modifying the default shot
    shot = p.shot(SHOT)
    def set_duration(s):
        s.duration = 4
    p.update_shot(SHOT, set_duration)

    # Create and approve keyframe
    _ok_take(p, "k001")
    approve(p, SHOT, "k001")

    # Create video take with overrides
    from filmkit.models import TakeOverrides
    overrides = TakeOverrides(prompt="p", duration=2, end_frame="hold")
    _ok_take(p, "v002", source_keyframe="k001", overrides=overrides)

    # Approve the video take
    approve(p, SHOT, "v002")

    # Reload shot from disk and verify
    p_reloaded = Project.load(root)
    s = p_reloaded.shot(SHOT)
    assert s.duration == 2, f"Expected duration 2, got {s.duration}"
    assert s.end_frame == "hold", f"Expected end_frame 'hold', got {s.end_frame}"
    assert s.status is Status.approved
    assert s.approved.video == "v002"
    # Verify action is unchanged
    assert s.action == "Mira looks out of the window"


def test_approving_video_with_overrides_keeps_existing_end_frame(make_project):
    """A shot with end_frame: k002 should keep k002 even if video take has overrides."""
    root = make_project()
    p = Project.load(root)

    # Set end_frame to k002
    def set_end_frame(s):
        s.end_frame = "k002"
    p.update_shot(SHOT, set_end_frame)

    # Create and approve keyframe
    _ok_take(p, "k001")
    approve(p, SHOT, "k001")

    # Create video take with overrides that try to change end_frame
    from filmkit.models import TakeOverrides
    overrides = TakeOverrides(prompt="p", duration=2, end_frame="hold")
    _ok_take(p, "v001", source_keyframe="k001", overrides=overrides)

    # Approve the video take
    approve(p, SHOT, "v001")

    # Reload and verify end_frame was NOT overridden
    p_reloaded = Project.load(root)
    s = p_reloaded.shot(SHOT)
    assert s.end_frame == "k002", f"Expected end_frame 'k002', got {s.end_frame}"
    assert s.status is Status.approved


def test_approving_keyframe_with_overrides_ignores_overrides(make_project):
    """Approving a keyframe take with overrides should only change the approval, not duration/end_frame."""
    root = make_project()
    p = Project.load(root)

    # Set initial duration
    def set_duration(s):
        s.duration = 3
    p.update_shot(SHOT, set_duration)

    # Create keyframe take with overrides (should be ignored)
    from filmkit.models import TakeOverrides
    overrides = TakeOverrides(prompt="p", duration=2, end_frame="hold")
    _ok_take(p, "k001", overrides=overrides)

    # Approve the keyframe
    approve(p, SHOT, "k001")

    # Reload and verify duration and end_frame unchanged
    p_reloaded = Project.load(root)
    s = p_reloaded.shot(SHOT)
    assert s.duration == 3, f"Expected duration 3, got {s.duration}"
    assert s.end_frame is None, f"Expected end_frame None, got {s.end_frame}"
    assert s.status is Status.keyframe_approved
    assert s.approved.keyframe == "k001"
