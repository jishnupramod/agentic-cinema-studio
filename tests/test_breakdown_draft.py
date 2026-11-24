import hashlib

import pytest

from filmkit.breakdown import (
    BreakdownDraft,
    CharacterDraft,
    Drafter,
    DraftContext,
    DrafterError,
    DraftProblem,
    LocationDraft,
    Outline,
    SceneDraft,
    ShotDraft,
    StyleDraft,
    check_outline,
    check_shots,
    normalize_id,
    split_whole,
)
from filmkit.models import Character, Location

# A 9-line script: a kitchen scene (lines 1-4) and a hall scene (lines 5-9), no title line.
SCRIPT_A = "\n".join(
    [
        "INT. KITCHEN - DAY",
        "",
        "Mira waves at the camera.",
        "",
        "INT. HALL - DAY",
        "",
        "Theo walks in.",
        "",
        "THE END",
    ]
)

# A 10-line script with a title line (ignored for coverage) and one stray uncovered line (6).
SCRIPT_B = "\n".join(
    [
        "# My Script",
        "INT. KITCHEN - DAY",
        "",
        "Mira waves.",
        "",
        "SOME STRAY NOTE",
        "",
        "INT. HALL - DAY",
        "",
        "Theo walks in.",
    ]
)

# A 10-line script with a two-line uncovered run (5-6).
SCRIPT_C = "\n".join(
    [
        "INT. KITCHEN - DAY",
        "",
        "Mira waves.",
        "",
        "STRAY LINE ONE",
        "STRAY LINE TWO",
        "",
        "INT. HALL - DAY",
        "",
        "Theo walks in.",
    ]
)

# An 8-line script whose only gap between scenes is blank lines.
SCRIPT_D = "\n".join(
    [
        "INT. KITCHEN - DAY",
        "",
        "Mira waves.",
        "",
        "",
        "INT. HALL - DAY",
        "",
        "Theo walks in.",
    ]
)


def make_ctx(
    script,
    characters=None,
    locations=None,
    has_style=False,
    pace="normal",
    min_shot_s=2.0,
    max_shot_s=4.0,
):
    return DraftContext(
        script=script,
        characters=characters or {},
        locations=locations or {},
        has_style=has_style,
        pace=pace,
        min_shot_s=min_shot_s,
        max_shot_s=max_shot_s,
    )


SCENE = SceneDraft(id="s01", heading="Kitchen", location="kitchen", script_span=(1, 9))
OUTLINE_STUB = Outline(
    scenes=[SCENE],
    characters=[CharacterDraft(id="mira", name="Mira", tokens="tok")],
    locations=[LocationDraft(id="kitchen", name="Kitchen", tokens="tok")],
)


# ---------------------------------------------------------------------------
# normalize_id
# ---------------------------------------------------------------------------


def test_normalize_id_basic():
    assert normalize_id("The Girl!") == "the_girl"


def test_normalize_id_collapses_runs_and_strips_edges():
    assert normalize_id("  Old---Barn__2  ") == "old_barn_2"


def test_normalize_id_empty_or_all_punctuation_raises():
    with pytest.raises(ValueError):
        normalize_id("   ")
    with pytest.raises(ValueError):
        normalize_id("!!!")


# ---------------------------------------------------------------------------
# DraftContext
# ---------------------------------------------------------------------------


def test_numbered_script_format():
    ctx = make_ctx("Alpha\nBeta\nGamma")
    assert ctx.numbered_script == "  1| Alpha\n  2| Beta\n  3| Gamma"


def test_scene_text_returns_exact_span_lines():
    ctx = make_ctx(SCRIPT_A)
    scene = SceneDraft(id="s", heading="H", script_span=(5, 7))
    assert ctx.scene_text(scene) == "INT. HALL - DAY\n\nTheo walks in."


def test_scene_text_clamps_out_of_range_span():
    ctx = make_ctx(SCRIPT_A)
    scene = SceneDraft(id="s", heading="H", script_span=(0, 1000))
    assert ctx.scene_text(scene) == ctx.script


def test_script_hash_is_sha256_hex_of_script():
    ctx = make_ctx(SCRIPT_A)
    assert ctx.script_hash() == hashlib.sha256(SCRIPT_A.encode("utf-8")).hexdigest()


def test_scene_hash_is_sha256_hex_of_scene_text():
    ctx = make_ctx(SCRIPT_A)
    scene = SceneDraft(id="s", heading="H", script_span=(1, 4))
    assert ctx.scene_hash(scene) == hashlib.sha256(ctx.scene_text(scene).encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# DraftProblem / DrafterError
# ---------------------------------------------------------------------------


def test_draft_problem_defaults_undefined_to_empty_list():
    err = DraftProblem("bad draft")
    assert err.message == "bad draft"
    assert err.undefined == []


def test_draft_problem_carries_undefined_list():
    err = DraftProblem("bad draft", undefined=["ghost"])
    assert err.undefined == ["ghost"]


def test_drafter_error_defaults_and_fields():
    err = DrafterError("boom")
    assert err.message == "boom"
    assert err.unavailable is False
    err2 = DrafterError("quota exceeded", unavailable=True)
    assert err2.message == "quota exceeded"
    assert err2.unavailable is True


# ---------------------------------------------------------------------------
# Drafter protocol
# ---------------------------------------------------------------------------


def test_drafter_protocol_matches_a_conforming_class():
    class Dummy:
        name = "dummy"
        warnings: list = []

        def outline(self, ctx):
            raise NotImplementedError

        def scene_shots(self, ctx, outline, scene, previous, how="call", undefined=None):
            raise NotImplementedError

        def whole(self, ctx, how="call"):
            raise NotImplementedError

    assert isinstance(Dummy(), Drafter)


def test_drafter_protocol_rejects_incomplete_class():
    class Incomplete:
        name = "incomplete"

    assert not isinstance(Incomplete(), Drafter)


# ---------------------------------------------------------------------------
# check_outline
# ---------------------------------------------------------------------------


def test_check_outline_requires_at_least_one_scene():
    ctx = make_ctx(SCRIPT_A)
    with pytest.raises(DraftProblem):
        check_outline(Outline(scenes=[]), ctx)


def test_check_outline_renumbers_scenes_by_span_order():
    ctx = make_ctx(SCRIPT_A)
    outline = Outline(
        scenes=[
            SceneDraft(id="scene_hall", heading="Hall", script_span=(5, 9)),
            SceneDraft(id="scene_kitchen", heading="Kitchen", script_span=(1, 4)),
        ]
    )
    cleaned, warnings = check_outline(outline, ctx)
    assert [s.id for s in cleaned.scenes] == ["s01", "s02"]
    assert cleaned.scenes[0].heading == "Kitchen"
    assert cleaned.scenes[0].script_span == (1, 4)
    assert cleaned.scenes[1].heading == "Hall"
    assert cleaned.scenes[1].script_span == (5, 9)
    assert warnings == []


def test_check_outline_clamps_span_into_script_bounds():
    ctx = make_ctx(SCRIPT_A)  # 9 lines
    outline = Outline(scenes=[SceneDraft(id="s", heading="H", script_span=(-3, 500))])
    cleaned, _ = check_outline(outline, ctx)
    assert cleaned.scenes[0].script_span == (1, 9)


def test_check_outline_clamps_inverted_span_into_order():
    ctx = make_ctx(SCRIPT_A)
    outline = Outline(scenes=[SceneDraft(id="s", heading="H", script_span=(9, 2))])
    cleaned, _ = check_outline(outline, ctx)
    start, end = cleaned.scenes[0].script_span
    assert start <= end


def test_check_outline_normalizes_scene_and_stub_ids():
    ctx = make_ctx(SCRIPT_A)
    outline = Outline(
        scenes=[
            SceneDraft(
                id="s", heading="H", characters=["The Girl!"], location="Old Barn", script_span=(1, 9)
            )
        ],
        characters=[CharacterDraft(id="The Girl!", name="The Girl", tokens="tok")],
        locations=[LocationDraft(id="Old Barn", name="Old Barn", tokens="tok")],
    )
    cleaned, _ = check_outline(outline, ctx)
    assert cleaned.scenes[0].characters == ["the_girl"]
    assert cleaned.scenes[0].location == "old_barn"
    assert cleaned.characters[0].id == "the_girl"
    assert cleaned.locations[0].id == "old_barn"


def test_check_outline_filters_blank_entries_from_scene_characters():
    ctx = make_ctx(SCRIPT_A, characters={"mira": Character(name="Mira", tokens="tok")})
    outline = Outline(
        scenes=[
            SceneDraft(
                id="s", heading="H", characters=["mira", "", "   "], script_span=(1, 9)
            )
        ],
    )
    cleaned, _ = check_outline(outline, ctx)
    assert cleaned.scenes[0].characters == ["mira"]


def test_check_outline_drops_stub_that_already_exists_in_bible():
    ctx = make_ctx(SCRIPT_A, characters={"hero": Character(name="Hero", tokens="tok")})
    outline = Outline(
        scenes=[SceneDraft(id="s", heading="H", characters=["hero"], script_span=(1, 9))],
        characters=[CharacterDraft(id="hero", name="Hero", tokens="tok")],
    )
    cleaned, _ = check_outline(outline, ctx)
    assert cleaned.characters == []


def test_check_outline_dedupes_stub_ids_keeping_first():
    ctx = make_ctx(SCRIPT_A)
    outline = Outline(
        scenes=[SceneDraft(id="s", heading="H", script_span=(1, 9))],
        characters=[
            CharacterDraft(id="hero", name="Hero First", tokens="tok1"),
            CharacterDraft(id="Hero", name="Hero Second", tokens="tok2"),
        ],
    )
    cleaned, _ = check_outline(outline, ctx)
    assert len(cleaned.characters) == 1
    assert cleaned.characters[0].name == "Hero First"


def test_check_outline_drops_style_when_bible_has_style():
    ctx = make_ctx(SCRIPT_A, has_style=True)
    outline = Outline(
        scenes=[SceneDraft(id="s", heading="H", script_span=(1, 9))],
        style=StyleDraft(preamble="p"),
    )
    cleaned, _ = check_outline(outline, ctx)
    assert cleaned.style is None


def test_check_outline_keeps_style_when_bible_has_none():
    ctx = make_ctx(SCRIPT_A, has_style=False)
    outline = Outline(
        scenes=[SceneDraft(id="s", heading="H", script_span=(1, 9))],
        style=StyleDraft(preamble="p"),
    )
    cleaned, _ = check_outline(outline, ctx)
    assert cleaned.style == StyleDraft(preamble="p")


def test_check_outline_raises_for_undefined_character():
    ctx = make_ctx(SCRIPT_A)
    outline = Outline(
        scenes=[SceneDraft(id="s", heading="H", characters=["ghost"], script_span=(1, 9))]
    )
    with pytest.raises(DraftProblem) as exc:
        check_outline(outline, ctx)
    assert exc.value.undefined == ["ghost"]


def test_check_outline_reports_uncovered_non_blank_run_and_ignores_title_line():
    ctx = make_ctx(SCRIPT_B)
    outline = Outline(
        scenes=[
            SceneDraft(id="a", heading="Kitchen", script_span=(2, 4)),
            SceneDraft(id="b", heading="Hall", script_span=(8, 10)),
        ]
    )
    _, warnings = check_outline(outline, ctx)
    assert warnings == ["script lines 6–6 are not in any scene"]


def test_check_outline_reports_multi_line_uncovered_run():
    ctx = make_ctx(SCRIPT_C)
    outline = Outline(
        scenes=[
            SceneDraft(id="a", heading="Kitchen", script_span=(1, 3)),
            SceneDraft(id="b", heading="Hall", script_span=(8, 10)),
        ]
    )
    _, warnings = check_outline(outline, ctx)
    assert warnings == ["script lines 5–6 are not in any scene"]


def test_check_outline_blank_only_gap_produces_no_warning():
    ctx = make_ctx(SCRIPT_D)
    outline = Outline(
        scenes=[
            SceneDraft(id="a", heading="Kitchen", script_span=(1, 3)),
            SceneDraft(id="b", heading="Hall", script_span=(6, 8)),
        ]
    )
    _, warnings = check_outline(outline, ctx)
    assert warnings == []


def test_check_outline_does_not_mutate_input():
    ctx = make_ctx(SCRIPT_A)
    scene = SceneDraft(id="orig", heading="H", characters=["Mira!"], script_span=(100, 200))
    outline = Outline(
        scenes=[scene], characters=[CharacterDraft(id="mira", name="Mira", tokens="tok")]
    )
    check_outline(outline, ctx)
    assert scene.id == "orig"
    assert scene.script_span == (100, 200)
    assert scene.characters == ["Mira!"]


# ---------------------------------------------------------------------------
# check_shots
# ---------------------------------------------------------------------------


def test_check_shots_requires_at_least_one_shot():
    ctx = make_ctx(SCRIPT_A)
    with pytest.raises(DraftProblem):
        check_shots([], SCENE, OUTLINE_STUB, ctx)


def test_check_shots_forces_scene_id():
    ctx = make_ctx(SCRIPT_A)
    shots = [ShotDraft(scene="wrong", duration=3, action="a")]
    cleaned = check_shots(shots, SCENE, OUTLINE_STUB, ctx)
    assert cleaned[0].scene == "s01"


def test_check_shots_clamps_duration():
    ctx = make_ctx(SCRIPT_A, min_shot_s=2.0, max_shot_s=4.0)
    shots = [
        ShotDraft(scene="s01", duration=0.5, action="a"),
        ShotDraft(scene="s01", duration=9, action="b"),
        ShotDraft(scene="s01", duration=3, action="c"),
    ]
    cleaned = check_shots(shots, SCENE, OUTLINE_STUB, ctx)
    assert [s.duration for s in cleaned] == [2, 4, 3]


def test_check_shots_keeps_end_frame_only_when_hold():
    ctx = make_ctx(SCRIPT_A)
    shots = [
        ShotDraft(scene="s01", duration=3, action="a", end_frame="k001"),
        ShotDraft(scene="s01", duration=3, action="b", end_frame="hold"),
        ShotDraft(scene="s01", duration=3, action="c"),
    ]
    cleaned = check_shots(shots, SCENE, OUTLINE_STUB, ctx)
    assert cleaned[0].end_frame is None
    assert cleaned[1].end_frame == "hold"
    assert cleaned[2].end_frame is None


def test_check_shots_forces_first_shot_start_from_keyframe_and_keeps_others():
    ctx = make_ctx(SCRIPT_A)
    shots = [
        ShotDraft(scene="s01", duration=3, action="a", start_from="previous_shot"),
        ShotDraft(scene="s01", duration=3, action="b", start_from="previous_shot"),
    ]
    cleaned = check_shots(shots, SCENE, OUTLINE_STUB, ctx)
    assert cleaned[0].start_from == "keyframe"
    assert cleaned[1].start_from == "previous_shot"


def test_check_shots_normalizes_character_ids():
    ctx = make_ctx(SCRIPT_A)
    shots = [ShotDraft(scene="s01", duration=3, action="a", characters=["Mira!"])]
    cleaned = check_shots(shots, SCENE, OUTLINE_STUB, ctx)
    assert cleaned[0].characters == ["mira"]


def test_check_shots_filters_blank_entries_from_characters():
    ctx = make_ctx(SCRIPT_A)
    shots = [ShotDraft(scene="s01", duration=3, action="a", characters=["mira", "", "   "])]
    cleaned = check_shots(shots, SCENE, OUTLINE_STUB, ctx)
    assert cleaned[0].characters == ["mira"]


def test_check_shots_location_defaults_to_scene_location():
    ctx = make_ctx(SCRIPT_A)
    shots = [ShotDraft(scene="s01", duration=3, action="a")]
    cleaned = check_shots(shots, SCENE, OUTLINE_STUB, ctx)
    assert cleaned[0].location == "kitchen"


def test_check_shots_blank_location_defaults_to_scene_location():
    ctx = make_ctx(SCRIPT_A)
    shots = [ShotDraft(scene="s01", duration=3, action="a", location="   ")]
    cleaned = check_shots(shots, SCENE, OUTLINE_STUB, ctx)
    assert cleaned[0].location == "kitchen"


def test_check_shots_normalizes_explicit_location():
    ctx = make_ctx(SCRIPT_A)
    scene_no_loc = SceneDraft(id="s01", heading="Kitchen", script_span=(1, 9))
    outline = Outline(
        scenes=[scene_no_loc], locations=[LocationDraft(id="hallway", name="Hallway", tokens="tok")]
    )
    shots = [ShotDraft(scene="s01", duration=3, action="a", location="Hallway!")]
    cleaned = check_shots(shots, scene_no_loc, outline, ctx)
    assert cleaned[0].location == "hallway"


def test_check_shots_blank_action_raises():
    ctx = make_ctx(SCRIPT_A)
    shots = [ShotDraft(scene="s01", duration=3, action="   ")]
    with pytest.raises(DraftProblem):
        check_shots(shots, SCENE, OUTLINE_STUB, ctx)


def test_check_shots_dialogue_stripped_and_blank_becomes_none():
    ctx = make_ctx(SCRIPT_A)
    shots = [
        ShotDraft(scene="s01", duration=3, action="a", dialogue="  Hello there.  "),
        ShotDraft(scene="s01", duration=3, action="b", dialogue="   "),
        ShotDraft(scene="s01", duration=3, action="c"),
    ]
    cleaned = check_shots(shots, SCENE, OUTLINE_STUB, ctx)
    assert cleaned[0].dialogue == "Hello there."
    assert cleaned[1].dialogue is None
    assert cleaned[2].dialogue is None


def test_check_shots_raises_for_undefined_ids_sorted_and_unique():
    ctx = make_ctx(SCRIPT_A)
    shots = [
        ShotDraft(scene="s01", duration=3, action="a", characters=["ghost", "phantom"]),
        ShotDraft(scene="s01", duration=3, action="b", characters=["ghost"]),
    ]
    with pytest.raises(DraftProblem) as exc:
        check_shots(shots, SCENE, OUTLINE_STUB, ctx)
    assert exc.value.undefined == ["ghost", "phantom"]


def test_check_shots_does_not_mutate_input():
    ctx = make_ctx(SCRIPT_A)
    shot = ShotDraft(scene="wrong", duration=0.5, action="a")
    shots = [shot]
    check_shots(shots, SCENE, OUTLINE_STUB, ctx)
    assert shot.scene == "wrong"
    assert shot.duration == 0.5


# ---------------------------------------------------------------------------
# split_whole
# ---------------------------------------------------------------------------


def test_split_whole_remaps_shots_to_renumbered_scenes():
    ctx = make_ctx(SCRIPT_A)
    draft = BreakdownDraft(
        scenes=[
            SceneDraft(id="scene_b", heading="Hall", script_span=(5, 9)),
            SceneDraft(id="scene_a", heading="Kitchen", script_span=(1, 4)),
        ],
        shots=[
            ShotDraft(scene="scene_a", duration=3, action="Mira waves"),
            ShotDraft(scene="scene_b", duration=3, action="Theo walks in"),
        ],
    )
    cleaned, shots_by_scene, warnings = split_whole(draft, ctx)
    assert [s.id for s in cleaned.scenes] == ["s01", "s02"]
    assert [s.action for s in shots_by_scene["s01"]] == ["Mira waves"]
    assert shots_by_scene["s01"][0].scene == "s01"
    assert [s.action for s in shots_by_scene["s02"]] == ["Theo walks in"]
    assert shots_by_scene["s02"][0].scene == "s02"
    assert warnings == []


def test_split_whole_rejects_shot_with_unknown_scene():
    ctx = make_ctx(SCRIPT_A)
    draft = BreakdownDraft(
        scenes=[
            SceneDraft(id="scene_a", heading="Kitchen", script_span=(1, 4)),
            SceneDraft(id="scene_b", heading="Hall", script_span=(5, 9)),
        ],
        shots=[ShotDraft(scene="nope", duration=3, action="???")],
    )
    with pytest.raises(DraftProblem):
        split_whole(draft, ctx)


def test_split_whole_rejects_duplicate_raw_scene_ids():
    ctx = make_ctx(SCRIPT_A)
    draft = BreakdownDraft(
        scenes=[
            SceneDraft(id="dup", heading="Kitchen", script_span=(1, 4)),
            SceneDraft(id="dup", heading="Hall", script_span=(5, 9)),
        ],
        shots=[ShotDraft(scene="dup", duration=3, action="a")],
    )
    with pytest.raises(DraftProblem) as exc:
        split_whole(draft, ctx)
    assert "dup" in exc.value.message


def test_split_whole_returns_raw_shots_not_yet_check_shots_ed():
    ctx = make_ctx(SCRIPT_A, min_shot_s=2.0, max_shot_s=4.0)
    draft = BreakdownDraft(
        scenes=[SceneDraft(id="scene_a", heading="Kitchen", script_span=(1, 4))],
        shots=[ShotDraft(scene="scene_a", duration=0.5, action="a", end_frame="k001")],
    )
    _, shots_by_scene, _ = split_whole(draft, ctx)
    shot = shots_by_scene["s01"][0]
    assert shot.duration == 0.5
    assert shot.end_frame == "k001"


def test_split_whole_includes_empty_list_for_scene_with_no_shots():
    ctx = make_ctx(SCRIPT_A)
    draft = BreakdownDraft(
        scenes=[
            SceneDraft(id="scene_a", heading="Kitchen", script_span=(1, 4)),
            SceneDraft(id="scene_b", heading="Hall", script_span=(5, 9)),
        ],
        shots=[ShotDraft(scene="scene_a", duration=3, action="a")],
    )
    _, shots_by_scene, _ = split_whole(draft, ctx)
    assert shots_by_scene["s02"] == []


def test_split_whole_returns_outline_warnings():
    ctx = make_ctx(SCRIPT_B)
    draft = BreakdownDraft(
        scenes=[
            SceneDraft(id="a", heading="Kitchen", script_span=(2, 4)),
            SceneDraft(id="b", heading="Hall", script_span=(8, 10)),
        ],
        shots=[],
    )
    _, _, warnings = split_whole(draft, ctx)
    assert warnings == ["script lines 6–6 are not in any scene"]
