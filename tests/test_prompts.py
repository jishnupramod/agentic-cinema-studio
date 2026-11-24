from filmkit.project import Project
from filmkit.prompts import keyframe_prompt, motion_prompt, select_refs


def test_keyframe_prompt_order(make_project):
    p = Project.load(make_project())
    assert keyframe_prompt(p, p.shot("s01_sh01")) == (
        "flat 2D animation, bold outlines. Mira, girl with red scarf. "
        "inside a stone lighthouse. Mira looks out of the window. wide shot")


def test_keyframe_prompt_skips_empty_parts(make_project):
    p = Project.load(make_project())
    assert keyframe_prompt(p, p.shot("s02_sh01")) == (
        "flat 2D animation, bold outlines. Tom, tall boy in green coat. Tom keeps walking")


def test_motion_prompt(make_project):
    p = Project.load(make_project())
    assert motion_prompt(p, p.shot("s01_sh02")) == "Tom enters and waves. medium shot, slow pan. 2D animation"


def test_keyframe_prompt_with_text_override_replaces_action_and_camera(make_project):
    p = Project.load(make_project())
    assert keyframe_prompt(p, p.shot("s01_sh01"), "She waves slowly") == (
        "flat 2D animation, bold outlines. Mira, girl with red scarf. "
        "inside a stone lighthouse. She waves slowly")


def test_motion_prompt_with_text_override_replaces_action_and_camera(make_project):
    p = Project.load(make_project())
    assert motion_prompt(p, p.shot("s01_sh01"), "She waves slowly") == "She waves slowly. 2D animation"


def test_dialogue_never_appears_in_keyframe_or_motion_prompt(make_project):
    p = Project.load(make_project())
    shot = p.shot("s01_sh01")
    shot.dialogue = "MIRA: Look!"
    assert "Look" not in keyframe_prompt(p, shot)
    assert "Look" not in motion_prompt(p, shot)


def test_select_refs_priority_and_cap(make_project):
    p = Project.load(make_project())
    rel = lambda paths: [str(x.relative_to(p.root / "bible")) for x in paths]
    two_chars = p.shot("s01_sh02")
    assert rel(select_refs(p, two_chars, 3)) == [
        "characters/mira/refs/a_sheet.png", "characters/tom/refs/a_sheet.png", "style/style1.png"]
    one_char_loc = p.shot("s01_sh01")
    assert rel(select_refs(p, one_char_loc, 10)) == [
        "characters/mira/refs/a_sheet.png", "locations/lighthouse/refs/wide.png", "style/style1.png",
        "characters/mira/refs/b_side.png"]
    assert rel(select_refs(p, one_char_loc, 2)) == [
        "characters/mira/refs/a_sheet.png", "locations/lighthouse/refs/wide.png"]
    assert select_refs(p, two_chars, 0) == []
