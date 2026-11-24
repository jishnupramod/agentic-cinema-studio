from PIL import Image
from filmkit.backends.fake import FakeBackend
from filmkit.export.contact_sheet import _keyframe_path, _label, write_contact_sheet
from filmkit.pipeline import run_keyframes
from filmkit.project import Project
from filmkit.state import approve


def test_contact_sheet_grid(make_project):
    p = Project.load(make_project())
    run_keyframes(p, FakeBackend(), log=lambda *a: None)   # third shot has no keyframe -> placeholder
    out = write_contact_sheet(p, columns=2)
    assert out == p.root / "export/contact_sheet.png"
    w, h = Image.open(out).size
    assert w == 2 * 320 and h == 2 * (192 + 24)             # 3 shots -> 2 rows; cell = thumb + label strip


def test_contact_sheet_size_unchanged_with_picks(make_project):
    p = Project.load(make_project())
    run_keyframes(p, FakeBackend(), log=lambda *a: None)
    picks = {"s01_sh01": ("k001", "pass"), "s01_sh02": (None, "needs_you")}
    out = write_contact_sheet(p, columns=2, picks=picks)
    w, h = Image.open(out).size
    assert w == 2 * 320 and h == 2 * (192 + 24)             # cell size unchanged by picks


def test_keyframe_path_today_behaviour_with_no_picks(make_project):
    p = Project.load(make_project())
    run_keyframes(p, FakeBackend(), shot_ids=["s01_sh01"], takes=2, log=lambda *a: None)  # k001, k002

    assert _keyframe_path(p, p.shot("s01_sh01")) == p.take_file("s01_sh01", "k002")


def test_keyframe_path_prefers_recommended_take_over_latest(make_project):
    p = Project.load(make_project())
    run_keyframes(p, FakeBackend(), shot_ids=["s01_sh01"], takes=2, log=lambda *a: None)  # k001, k002

    assert _keyframe_path(p, p.shot("s01_sh01"), recommended="k001") == p.take_file("s01_sh01", "k001")


def test_keyframe_path_approved_still_wins_over_recommended(make_project):
    p = Project.load(make_project())
    run_keyframes(p, FakeBackend(), shot_ids=["s01_sh01"], takes=2, log=lambda *a: None)
    approve(p, "s01_sh01", "k001")

    assert _keyframe_path(p, p.shot("s01_sh01"), recommended="k002") == p.take_file("s01_sh01", "k001")


def test_keyframe_path_recommended_missing_falls_back_to_latest(make_project):
    p = Project.load(make_project())
    run_keyframes(p, FakeBackend(), shot_ids=["s01_sh01"], takes=2, log=lambda *a: None)  # k001, k002

    assert _keyframe_path(p, p.shot("s01_sh01"), recommended="k099") == p.take_file("s01_sh01", "k002")


# --- labels ---------------------------------------------------------------------

def test_label_without_picks_marks_an_approved_shot(make_project):
    p = Project.load(make_project())
    run_keyframes(p, FakeBackend(), shot_ids=["s01_sh01"], log=lambda *a: None)
    approve(p, "s01_sh01", "k001")

    assert _label(p.shot("s01_sh01"), None) == "s01_sh01 [keyframe_approved] ✓"


def test_label_keeps_the_approved_mark_when_picks_are_given(make_project):
    """The ✓ is the only thing on the sheet that says "this one is locked in" — a
    verdict mark next to it must not replace it."""
    p = Project.load(make_project())
    run_keyframes(p, FakeBackend(), shot_ids=["s01_sh01"], log=lambda *a: None)
    approve(p, "s01_sh01", "k001")

    assert _label(p.shot("s01_sh01"), ("k001", "pass")) == "s01_sh01 [keyframe_approved] ✓ PASS"


def test_label_hides_the_verdict_when_a_different_take_is_approved(make_project):
    """The thumbnail shows the approved k001; the verdict belongs to k002, so showing
    it here would label the wrong image."""
    p = Project.load(make_project())
    run_keyframes(p, FakeBackend(), shot_ids=["s01_sh01"], takes=2, log=lambda *a: None)
    approve(p, "s01_sh01", "k001")

    assert _label(p.shot("s01_sh01"), ("k002", "needs_you")) == "s01_sh01 [keyframe_approved] ✓"


def test_label_shows_the_verdict_when_nothing_is_approved(make_project):
    p = Project.load(make_project())
    run_keyframes(p, FakeBackend(), shot_ids=["s01_sh01"], log=lambda *a: None)

    shot = p.shot("s01_sh01")
    assert _label(shot, ("k001", "needs_you")) == "s01_sh01 [keyframe_ready]   FAIL"
    assert _label(shot, ("k001", "unreviewed")) == "s01_sh01 [keyframe_ready]   ?"
    assert _label(shot, (None, "needs_you")) == "s01_sh01 [keyframe_ready]  "
