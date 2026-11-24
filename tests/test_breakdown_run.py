import json
from pathlib import Path

import pytest
import yaml

from filmkit.breakdown.assemble import AssembleResult
from filmkit.breakdown.draft import DrafterError
from filmkit.breakdown.fake import FakeDrafter
from filmkit.breakdown.run import BreakdownResult, read_script, resolve_mode, run_breakdown
from filmkit.models import Film
from filmkit.project import ProjectError
from filmkit.scaffold import init_project

# A 9-line two-scene script: a kitchen scene (lines 1-4) and a hall scene (lines 5-9).
SCRIPT = "\n".join(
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

# The model's own (pre-renumbering) scene ids are "kitchen"/"hall"; check_outline
# renumbers them to s01/s02 in script-span order.
OUTLINE_DATA = {
    "scenes": [
        {"id": "kitchen", "heading": "Kitchen", "script_span": [1, 4]},
        {"id": "hall", "heading": "Hall", "script_span": [5, 9]},
    ]
}
SCENES_DATA = {
    "kitchen": [[{"action": "Mira waves", "duration": 3}]],
    "hall": [[{"action": "Theo walks in", "duration": 3}]],
}

# A 9-line script with one stray, uncovered line (5) between the two scenes.
GAPPY_SCRIPT = "\n".join(
    [
        "INT. KITCHEN - DAY",
        "",
        "Mira waves at the camera.",
        "",
        "STRAY NOTE HERE",
        "",
        "INT. HALL - DAY",
        "",
        "Theo walks in.",
    ]
)
GAPPY_OUTLINE = {
    "scenes": [
        {"id": "kitchen", "heading": "Kitchen", "script_span": [1, 4]},
        {"id": "hall", "heading": "Hall", "script_span": [7, 9]},
    ]
}


def _project_with_script(tmp_path: Path, script: str = SCRIPT, name: str = "film") -> Path:
    root = tmp_path / name
    init_project(root, blank=True)
    (root / "script.md").write_text(script)
    return root


def _load_film(root: Path) -> Film:
    return Film.model_validate(yaml.safe_load((root / "film.yaml").read_text()))


def _touch_take_sidecar(root: Path, shot_id: str, take_id: str = "k001") -> None:
    d = root / "takes" / shot_id / "keyframe"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{take_id}.json").write_text("{}")


# ---------------------------------------------------------------------------
# resolve_mode
# ---------------------------------------------------------------------------


def test_resolve_mode_599_words_is_single():
    assert resolve_mode("auto", " ".join(["word"] * 599)) == "single"


def test_resolve_mode_600_words_is_scenes():
    assert resolve_mode("auto", " ".join(["word"] * 600)) == "scenes"


def test_resolve_mode_explicit_modes_are_unchanged():
    short_script = "one two three"
    long_script = " ".join(["word"] * 1000)
    for mode in ("scenes", "single", "agent"):
        assert resolve_mode(mode, short_script) == mode
        assert resolve_mode(mode, long_script) == mode


# ---------------------------------------------------------------------------
# read_script
# ---------------------------------------------------------------------------


def test_read_script_missing_raises(tmp_path):
    with pytest.raises(ProjectError):
        read_script(tmp_path)


def test_read_script_blank_raises(tmp_path):
    (tmp_path / "script.md").write_text("   \n\n   \n")
    with pytest.raises(ProjectError):
        read_script(tmp_path)


def test_read_script_placeholder_raises(tmp_path):
    init_project(tmp_path, title="My Film", blank=True)
    with pytest.raises(ProjectError):
        read_script(tmp_path)


def test_read_script_returns_real_script_text(tmp_path):
    root = _project_with_script(tmp_path)
    assert read_script(root) == SCRIPT


# ---------------------------------------------------------------------------
# scenes mode: happy path, resume, force, pace
# ---------------------------------------------------------------------------


def test_scenes_mode_happy_path_on_blank_project(tmp_path):
    root = _project_with_script(tmp_path)
    film = _load_film(root)
    drafter = FakeDrafter(outline=OUTLINE_DATA, scenes=SCENES_DATA)

    result = run_breakdown(root, film, drafter, mode="scenes")

    assert result.ok
    assert result.stopped is None
    assert [s.status for s in result.scenes] == ["drafted", "drafted"]
    assert drafter.calls == [
        ("outline", "-", "-"),
        ("scene_shots", "s01", "call"),
        ("scene_shots", "s02", "call"),
    ]

    shots = yaml.safe_load((root / "shots.yaml").read_text())
    assert [s["id"] for s in shots] == ["s01_sh01", "s02_sh01"]

    assert (root / "brain/breakdown/outline.json").exists()
    assert (root / "brain/breakdown/scenes/s01.json").exists()
    assert (root / "brain/breakdown/scenes/s02.json").exists()


def test_run_breakdown_defaults_mode_and_pace_from_film_config(tmp_path):
    root = _project_with_script(tmp_path)  # short script + film.breakdown.mode="auto"
    film = _load_film(root)
    drafter = FakeDrafter(outline=OUTLINE_DATA)

    result = run_breakdown(root, film, drafter)

    assert result.mode == "single"
    assert result.pace == "normal"


def test_rerun_after_clearing_shots_reuses_everything_with_no_calls(tmp_path):
    root = _project_with_script(tmp_path)
    film = _load_film(root)
    run_breakdown(root, film, FakeDrafter(outline=OUTLINE_DATA, scenes=SCENES_DATA), mode="scenes")

    (root / "shots.yaml").write_text(yaml.safe_dump([]))

    drafter2 = FakeDrafter(outline=OUTLINE_DATA, scenes=SCENES_DATA)
    result = run_breakdown(root, film, drafter2, mode="scenes")

    assert result.ok
    assert [s.status for s in result.scenes] == ["reused", "reused"]
    assert drafter2.calls == []
    shots = yaml.safe_load((root / "shots.yaml").read_text())
    assert [s["id"] for s in shots] == ["s01_sh01", "s02_sh01"]


def test_changing_one_scene_text_reasks_only_that_scene(tmp_path):
    root = _project_with_script(tmp_path)
    film = _load_film(root)
    run_breakdown(root, film, FakeDrafter(outline=OUTLINE_DATA, scenes=SCENES_DATA), mode="scenes")

    edited = SCRIPT.replace("Theo walks in.", "Theo walks in slowly.")
    (root / "script.md").write_text(edited)
    (root / "shots.yaml").write_text(yaml.safe_dump([]))

    drafter2 = FakeDrafter(outline=OUTLINE_DATA, scenes=SCENES_DATA)
    result = run_breakdown(root, film, drafter2, mode="scenes")

    # The outline is re-asked (whole-script hash changed) but only the hall
    # scene's own text changed, so only s02 is re-drafted.
    assert drafter2.calls == [
        ("outline", "-", "-"),
        ("scene_shots", "s02", "call"),
    ]
    assert [s.status for s in result.scenes] == ["reused", "drafted"]


def test_force_reasks_everything(tmp_path):
    root = _project_with_script(tmp_path)
    film = _load_film(root)
    run_breakdown(root, film, FakeDrafter(outline=OUTLINE_DATA, scenes=SCENES_DATA), mode="scenes")
    (root / "shots.yaml").write_text(yaml.safe_dump([]))

    drafter2 = FakeDrafter(outline=OUTLINE_DATA, scenes=SCENES_DATA)
    result = run_breakdown(root, film, drafter2, mode="scenes", force=True)

    assert drafter2.calls == [
        ("outline", "-", "-"),
        ("scene_shots", "s01", "call"),
        ("scene_shots", "s02", "call"),
    ]
    assert [s.status for s in result.scenes] == ["drafted", "drafted"]


def test_pace_override_invalidates_saved_scene_files(tmp_path):
    root = _project_with_script(tmp_path)
    film = _load_film(root)
    run_breakdown(root, film, FakeDrafter(outline=OUTLINE_DATA, scenes=SCENES_DATA), mode="scenes")
    (root / "shots.yaml").write_text(yaml.safe_dump([]))

    drafter2 = FakeDrafter(outline=OUTLINE_DATA, scenes=SCENES_DATA)
    result = run_breakdown(root, film, drafter2, mode="scenes", pace="dense")

    # The outline is unaffected by pace, but both scenes' saved shots were
    # drafted at the old pace and must be redone.
    assert drafter2.calls == [
        ("scene_shots", "s01", "call"),
        ("scene_shots", "s02", "call"),
    ]
    assert [s.status for s in result.scenes] == ["drafted", "drafted"]


def test_reused_scene_is_rechecked_against_tightened_max_shot_s(tmp_path):
    root = _project_with_script(tmp_path)
    film = _load_film(root)
    scenes = {
        "kitchen": [[{"action": "Mira waves", "duration": 3}]],
        "hall": [[{"action": "Theo walks in", "duration": 4}]],
    }
    run_breakdown(root, film, FakeDrafter(outline=OUTLINE_DATA, scenes=scenes), mode="scenes")
    first_shots = yaml.safe_load((root / "shots.yaml").read_text())
    assert next(s for s in first_shots if s["id"] == "s02_sh01")["duration"] == 4

    tightened_breakdown = film.breakdown.model_copy(update={"max_shot_s": 3})
    tightened_film = film.model_copy(update={"breakdown": tightened_breakdown})
    (root / "shots.yaml").write_text(yaml.safe_dump([]))

    drafter2 = FakeDrafter(outline=OUTLINE_DATA, scenes=scenes)
    result = run_breakdown(root, tightened_film, drafter2, mode="scenes")

    # Reused -- no drafter call -- but re-checked against today's limit.
    assert result.ok
    assert drafter2.calls == []
    assert [s.status for s in result.scenes] == ["reused", "reused"]
    shots = yaml.safe_load((root / "shots.yaml").read_text())
    assert next(s for s in shots if s["id"] == "s02_sh01")["duration"] == 3


# ---------------------------------------------------------------------------
# malformed / unreadable saved drafts
# ---------------------------------------------------------------------------


def test_garbage_outline_json_is_treated_as_absent_and_redrafted(tmp_path):
    root = _project_with_script(tmp_path)
    film = _load_film(root)
    run_breakdown(root, film, FakeDrafter(outline=OUTLINE_DATA, scenes=SCENES_DATA), mode="scenes")
    (root / "shots.yaml").write_text(yaml.safe_dump([]))

    (root / "brain/breakdown/outline.json").write_text("{not valid json at all")

    drafter2 = FakeDrafter(outline=OUTLINE_DATA, scenes=SCENES_DATA)
    result = run_breakdown(root, film, drafter2, mode="scenes")

    assert result.ok
    # The outline is re-drafted (garbage on disk counts as absent), but since
    # it comes back identical, both scenes' own saved files are still current.
    assert drafter2.calls == [("outline", "-", "-")]
    assert [s.status for s in result.scenes] == ["reused", "reused"]


def test_outline_json_missing_expected_keys_is_treated_as_absent(tmp_path):
    root = _project_with_script(tmp_path)
    film = _load_film(root)
    run_breakdown(root, film, FakeDrafter(outline=OUTLINE_DATA, scenes=SCENES_DATA), mode="scenes")
    (root / "shots.yaml").write_text(yaml.safe_dump([]))

    outline_file = root / "brain/breakdown/outline.json"
    cached = json.loads(outline_file.read_text())
    cached["outline"] = {"not": "an outline"}
    outline_file.write_text(json.dumps(cached))

    drafter2 = FakeDrafter(outline=OUTLINE_DATA, scenes=SCENES_DATA)
    result = run_breakdown(root, film, drafter2, mode="scenes")

    assert result.ok
    assert drafter2.calls == [("outline", "-", "-")]


def test_scene_file_missing_shots_key_is_treated_as_absent_and_redrafted(tmp_path):
    root = _project_with_script(tmp_path)
    film = _load_film(root)
    run_breakdown(root, film, FakeDrafter(outline=OUTLINE_DATA, scenes=SCENES_DATA), mode="scenes")
    (root / "shots.yaml").write_text(yaml.safe_dump([]))

    scene_file = root / "brain/breakdown/scenes/s02.json"
    cached = json.loads(scene_file.read_text())
    del cached["shots"]
    scene_file.write_text(json.dumps(cached))

    drafter2 = FakeDrafter(outline=OUTLINE_DATA, scenes=SCENES_DATA)
    result = run_breakdown(root, film, drafter2, mode="scenes")

    assert result.ok
    assert drafter2.calls == [("scene_shots", "s02", "call")]
    assert [s.status for s in result.scenes] == ["reused", "drafted"]


# ---------------------------------------------------------------------------
# repair and failure
# ---------------------------------------------------------------------------


def test_undefined_id_triggers_one_repair_then_succeeds(tmp_path):
    root = _project_with_script(tmp_path)
    film = _load_film(root)
    scenes = {
        "kitchen": [[{"action": "Mira waves", "duration": 3}]],
        "hall": [
            [{"action": "A ghost drifts by", "duration": 3, "characters": ["ghost"]}],
            [{"action": "Theo walks in", "duration": 3}],
        ],
    }
    drafter = FakeDrafter(outline=OUTLINE_DATA, scenes=scenes)

    result = run_breakdown(root, film, drafter, mode="scenes")

    assert result.ok
    assert result.scenes[1].status == "drafted"
    assert drafter.repairs == [[], [], ["ghost"]]
    assert drafter.calls == [
        ("outline", "-", "-"),
        ("scene_shots", "s01", "call"),
        ("scene_shots", "s02", "call"),
        ("scene_shots", "s02", "call"),
    ]


def test_scene_failing_twice_is_marked_failed_and_nothing_assembles(tmp_path):
    root = _project_with_script(tmp_path)
    film = _load_film(root)
    scenes = {
        "kitchen": [[{"action": "Mira waves", "duration": 3}]],
        "hall": [
            [{"action": "A ghost drifts by", "duration": 3, "characters": ["ghost"]}],
            [{"action": "Still a ghost", "duration": 3, "characters": ["ghost"]}],
        ],
    }
    drafter = FakeDrafter(outline=OUTLINE_DATA, scenes=scenes)

    result = run_breakdown(root, film, drafter, mode="scenes")

    assert result.assembled is None
    assert not result.ok
    assert result.scenes[0].status == "drafted"
    assert result.scenes[1].status == "failed"
    assert result.scenes[1].reason

    assert yaml.safe_load((root / "shots.yaml").read_text()) == []
    assert (root / "brain/breakdown/scenes/s01.json").exists()
    assert not (root / "brain/breakdown/scenes/s02.json").exists()

    # A re-run asks only the failed scene (its own saved file is missing).
    drafter2 = FakeDrafter(outline=OUTLINE_DATA, scenes={"hall": [[{"action": "Theo walks in", "duration": 3}]]})
    result2 = run_breakdown(root, film, drafter2, mode="scenes")
    assert drafter2.calls == [("scene_shots", "s02", "call")]
    assert result2.ok


def test_drafter_error_in_a_scene_fails_only_that_scene(tmp_path):
    root = _project_with_script(tmp_path)
    film = _load_film(root)
    drafter = FakeDrafter(
        outline=OUTLINE_DATA,
        scenes=SCENES_DATA,
        error=DrafterError("could not parse reply", unavailable=False),
        error_after=3,
    )

    result = run_breakdown(root, film, drafter, mode="scenes")

    assert result.assembled is None
    assert result.stopped is None
    assert result.scenes[0].status == "drafted"
    assert result.scenes[1].status == "failed"
    assert result.scenes[1].reason == "could not parse reply"


def test_drafter_unavailable_on_second_scene_stops_the_run(tmp_path):
    root = _project_with_script(tmp_path)
    film = _load_film(root)
    drafter = FakeDrafter(
        outline=OUTLINE_DATA,
        scenes=SCENES_DATA,
        error=DrafterError("brain is down", unavailable=True),
        error_after=3,
    )

    result = run_breakdown(root, film, drafter, mode="scenes")

    assert result.stopped == "brain is down"
    assert result.assembled is None
    assert [s.status for s in result.scenes] == ["drafted"]
    assert (root / "brain/breakdown/scenes/s01.json").exists()
    assert not (root / "brain/breakdown/scenes/s02.json").exists()


def test_drafter_error_at_outline_level_fails_the_run(tmp_path):
    root = _project_with_script(tmp_path)
    film = _load_film(root)
    drafter = FakeDrafter(error=DrafterError("bad outline call", unavailable=False), error_after=1)

    result = run_breakdown(root, film, drafter, mode="scenes")

    assert result.stopped is None
    assert result.assembled is None
    assert result.scenes == []
    assert "bad outline call" in result.warnings


def test_draft_problem_at_outline_level_gets_no_repair(tmp_path):
    root = _project_with_script(tmp_path)
    film = _load_film(root)
    bad_outline = {"scenes": [{"id": "s1", "heading": "Bad", "characters": ["ghost"], "script_span": [1, 9]}]}
    drafter = FakeDrafter(outline=bad_outline)

    result = run_breakdown(root, film, drafter, mode="scenes")

    assert result.assembled is None
    assert result.stopped is None
    assert result.scenes == []
    assert any("undefined" in w for w in result.warnings)
    # No repair call was made for the outline.
    assert drafter.calls == [("outline", "-", "-")]


# ---------------------------------------------------------------------------
# whole-film modes: single / agent
# ---------------------------------------------------------------------------


def test_single_mode_drafts_via_whole(tmp_path):
    root = _project_with_script(tmp_path)
    film = _load_film(root)
    drafter = FakeDrafter(outline=OUTLINE_DATA)

    result = run_breakdown(root, film, drafter, mode="single")

    assert result.ok
    assert drafter.calls == [("whole", "-", "call")]
    assert [s.id for s in result.outline.scenes] == ["s01", "s02"]
    shots = yaml.safe_load((root / "shots.yaml").read_text())
    assert [s["id"] for s in shots] == ["s01_sh01", "s02_sh01"]


def test_agent_mode_passes_how_agent_to_whole(tmp_path):
    root = _project_with_script(tmp_path)
    film = _load_film(root)
    drafter = FakeDrafter(outline=OUTLINE_DATA)

    result = run_breakdown(root, film, drafter, mode="agent")

    assert result.ok
    assert drafter.calls == [("whole", "-", "agent")]


def test_whole_mode_scene_check_failure_names_the_scene(tmp_path):
    root = _project_with_script(tmp_path)
    film = _load_film(root)
    whole_draft = {
        "scenes": [
            {"id": "kitchen", "heading": "Kitchen", "script_span": [1, 4]},
            {"id": "hall", "heading": "Hall", "script_span": [5, 9]},
        ],
        # "hall" gets no shots at all -> check_shots fails for that scene only.
        "shots": [{"scene": "kitchen", "duration": 3, "action": "Mira waves"}],
    }
    drafter = FakeDrafter(whole=whole_draft)

    result = run_breakdown(root, film, drafter, mode="single")

    assert result.assembled is None
    assert result.stopped is None
    warning = next(w for w in result.warnings if "s02" in w)
    # check_shots' own message already names the scene -- it must not be
    # prefixed a second time.
    assert warning.count("s02") == 1


def test_whole_mode_undefined_reference_message_is_prefixed_with_scene_once(tmp_path):
    root = _project_with_script(tmp_path)
    film = _load_film(root)
    whole_draft = {
        "scenes": [
            {"id": "kitchen", "heading": "Kitchen", "script_span": [1, 4]},
            {"id": "hall", "heading": "Hall", "script_span": [5, 9]},
        ],
        "shots": [
            {"scene": "kitchen", "duration": 3, "action": "Mira waves"},
            # "ghost" is undefined -- check_shots' own message for this case
            # does not name the scene, so run.py must add the prefix once.
            {"scene": "hall", "duration": 3, "action": "A ghost drifts by", "characters": ["ghost"]},
        ],
    }
    drafter = FakeDrafter(whole=whole_draft)

    result = run_breakdown(root, film, drafter, mode="single")

    assert result.assembled is None
    warning = next(w for w in result.warnings if "undefined" in w)
    assert warning.startswith("scene s02:")
    assert warning.count("scene s02") == 1


def test_project_error_from_assemble_propagates_unchanged(make_project):
    root = make_project()
    film = _load_film(root)
    drafter = FakeDrafter()

    with pytest.raises(ProjectError, match=r"shots\.yaml already has"):
        run_breakdown(root, film, drafter, mode="single")


# ---------------------------------------------------------------------------
# pre-checks: a run that cannot be written refuses before any drafter call
# ---------------------------------------------------------------------------


def test_whole_film_run_refuses_before_spending_a_drafter_call(make_project):
    root = make_project()  # already has three shots
    film = _load_film(root)
    drafter = FakeDrafter()

    with pytest.raises(ProjectError, match=r"shots\.yaml already has 3 shot\(s\)"):
        run_breakdown(root, film, drafter, mode="scenes")

    assert drafter.calls == []
    assert not (root / "brain/breakdown/outline.json").exists()


def test_scene_redo_refuses_a_duplicate_shot_id_before_spending_a_drafter_call(make_project):
    root = make_project()
    shots = yaml.safe_load((root / "shots.yaml").read_text())
    shots.insert(1, dict(shots[1]))  # duplicate "s01_sh02"
    (root / "shots.yaml").write_text(yaml.safe_dump(shots, sort_keys=False))
    film = _load_film(root)
    drafter = FakeDrafter()

    with pytest.raises(ProjectError, match="s01_sh02"):
        run_breakdown(root, film, drafter, mode="scenes", only_scene="s01")

    assert drafter.calls == []


# ---------------------------------------------------------------------------
# only_scene
# ---------------------------------------------------------------------------


def _redo_drafter() -> FakeDrafter:
    return FakeDrafter(
        outline={"scenes": [{"id": "s01", "heading": "Home", "location": "lighthouse", "script_span": [1, 1]}]},
        scenes={
            "s01": [
                [
                    {
                        "action": "Mira waves goodbye",
                        "duration": 3,
                        "characters": ["mira"],
                        "location": "lighthouse",
                        "camera": "medium",
                    }
                ]
            ]
        },
    )


def test_only_scene_redo_in_scenes_mode_uses_assembler_protection(make_project):
    root = make_project()
    _touch_take_sidecar(root, "s01_sh01")
    film = _load_film(root)
    drafter = _redo_drafter()

    result = run_breakdown(root, film, drafter, mode="scenes", only_scene="s01")

    assert result.ok
    assert result.assembled.kept == ["s01_sh01"]
    assert result.assembled.removed == ["s01_sh02"]
    assert result.assembled.written == ["s01_sh03"]
    assert drafter.calls == [("outline", "-", "-"), ("scene_shots", "s01", "call")]


def test_only_scene_redo_in_single_mode_calls_scene_shots_with_how_call(make_project):
    root = make_project()
    _touch_take_sidecar(root, "s01_sh01")
    film = _load_film(root)
    drafter = _redo_drafter()

    result = run_breakdown(root, film, drafter, mode="single", only_scene="s01")

    assert result.ok
    assert result.assembled.kept == ["s01_sh01"]
    assert drafter.calls == [("outline", "-", "-"), ("scene_shots", "s01", "call")]


def test_unknown_only_scene_raises_project_error(make_project):
    root = make_project()
    film = _load_film(root)
    drafter = FakeDrafter()

    with pytest.raises(ProjectError):
        run_breakdown(root, film, drafter, mode="scenes", only_scene="s99")


def test_scene_redo_always_reasks_its_scene(tmp_path):
    root = _project_with_script(tmp_path)
    film = _load_film(root)
    run_breakdown(root, film, FakeDrafter(outline=OUTLINE_DATA, scenes=SCENES_DATA), mode="scenes")

    # The filmmaker hand-edits a planned shot of s01 and asks for that scene again.
    shots = yaml.safe_load((root / "shots.yaml").read_text())
    shots[0]["action"] = "Mira hesitates, then waves"
    (root / "shots.yaml").write_text(yaml.safe_dump(shots, sort_keys=False))

    drafter2 = FakeDrafter(outline=OUTLINE_DATA, scenes=SCENES_DATA)
    result = run_breakdown(root, film, drafter2, mode="scenes", only_scene="s01")

    # The saved draft for s01 is still current, but a redo never reuses it.
    assert drafter2.calls == [("scene_shots", "s01", "call")]
    assert [s.status for s in result.scenes] == ["drafted"]
    redone = yaml.safe_load((root / "shots.yaml").read_text())
    assert [s["action"] for s in redone if s["scene"] == "s01"] == ["Mira waves"]


# ---------------------------------------------------------------------------
# only_scene: the outline behind a redo
# ---------------------------------------------------------------------------

# The same script with a new opening scene in front of it: the kitchen scene is no
# longer s01, so shots.yaml's scene ids would no longer mean what they meant.
PORCH_SCRIPT = "\n".join(
    [
        "INT. PORCH - NIGHT",
        "",
        "Mira locks the door.",
        "",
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
PORCH_OUTLINE = {
    "scenes": [
        {"id": "porch", "heading": "Porch", "script_span": [1, 4]},
        {"id": "kitchen", "heading": "Kitchen", "script_span": [5, 8]},
        {"id": "hall", "heading": "Hall", "script_span": [9, 13]},
    ]
}
PORCH_SCENES = {
    "porch": [[{"action": "Mira locks the door", "duration": 3}]],
    "kitchen": [[{"action": "Mira waves", "duration": 3}]],
    "hall": [[{"action": "Theo walks in", "duration": 3}]],
}


def _breakdown_two_scenes(tmp_path) -> Path:
    root = _project_with_script(tmp_path)
    run_breakdown(
        root, _load_film(root), FakeDrafter(outline=OUTLINE_DATA, scenes=SCENES_DATA), mode="scenes"
    )
    return root


def test_scene_redo_with_force_never_reasks_the_outline(tmp_path):
    root = _breakdown_two_scenes(tmp_path)
    film = _load_film(root)

    drafter2 = FakeDrafter(outline=OUTLINE_DATA, scenes=SCENES_DATA)
    result = run_breakdown(root, film, drafter2, mode="scenes", only_scene="s02", force=True)

    assert result.ok
    assert drafter2.calls == [("scene_shots", "s02", "call")]


def test_scene_redo_refuses_an_outline_that_would_remap_scene_ids(tmp_path):
    root = _breakdown_two_scenes(tmp_path)
    film = _load_film(root)
    (root / "script.md").write_text(PORCH_SCRIPT)
    shots_before = (root / "shots.yaml").read_text()
    outline_before = (root / "brain/breakdown/outline.json").read_text()

    drafter2 = FakeDrafter(outline=PORCH_OUTLINE, scenes=PORCH_SCENES)
    with pytest.raises(ProjectError) as excinfo:
        run_breakdown(root, film, drafter2, mode="scenes", only_scene="s01")

    message = str(excinfo.value)
    assert "s01 — Kitchen" in message and "s02 — Hall" in message      # the saved outline
    assert "s01 — Porch" in message and "s03 — Hall" in message        # the new one
    assert "--accept-outline" in message
    assert drafter2.calls == [("outline", "-", "-")]                   # no scene was drafted
    assert (root / "shots.yaml").read_text() == shots_before
    assert (root / "brain/breakdown/outline.json").read_text() == outline_before


def test_scene_redo_with_accept_outline_adopts_the_new_outline_and_warns(tmp_path):
    root = _breakdown_two_scenes(tmp_path)
    film = _load_film(root)
    (root / "script.md").write_text(PORCH_SCRIPT)

    drafter2 = FakeDrafter(outline=PORCH_OUTLINE, scenes=PORCH_SCENES)
    result = run_breakdown(
        root, film, drafter2, mode="scenes", only_scene="s01", accept_outline=True
    )

    assert result.ok
    warning = next(w for w in result.warnings if w.startswith("outline changed:"))
    assert "s01 — Kitchen" in warning and "s01 — Porch" in warning
    saved = json.loads((root / "brain/breakdown/outline.json").read_text())
    assert [s["heading"] for s in saved["outline"]["scenes"]] == ["Porch", "Kitchen", "Hall"]
    # the one-off warning is reported, not baked into the saved outline
    assert not any(w.startswith("outline changed") for w in saved["warnings"])


def test_scene_redo_adopts_a_compatible_outline_after_a_text_edit(tmp_path):
    root = _breakdown_two_scenes(tmp_path)
    film = _load_film(root)
    hash_before = json.loads((root / "brain/breakdown/outline.json").read_text())["script_hash"]
    (root / "script.md").write_text(SCRIPT.replace("Mira waves at", "Mira waves slowly at"))

    drafter2 = FakeDrafter(outline=OUTLINE_DATA, scenes=SCENES_DATA)
    result = run_breakdown(root, film, drafter2, mode="scenes", only_scene="s01")

    assert result.ok
    assert drafter2.calls == [("outline", "-", "-"), ("scene_shots", "s01", "call")]
    assert not any(w.startswith("outline changed") for w in result.warnings)
    saved = json.loads((root / "brain/breakdown/outline.json").read_text())
    assert saved["script_hash"] != hash_before  # the new outline was adopted and saved


def test_scene_redo_compares_headings_ignoring_case_and_spacing(tmp_path):
    root = _breakdown_two_scenes(tmp_path)
    film = _load_film(root)
    (root / "script.md").write_text(SCRIPT.replace("Mira waves at", "Mira waves slowly at"))

    restyled = {
        "scenes": [
            {"id": "kitchen", "heading": "  KITCHEN  ", "script_span": [1, 4]},
            {"id": "hall", "heading": "hall", "script_span": [5, 9]},
        ]
    }
    drafter2 = FakeDrafter(outline=restyled, scenes=SCENES_DATA)
    result = run_breakdown(root, film, drafter2, mode="scenes", only_scene="s01")

    assert result.ok
    assert not any(w.startswith("outline changed") for w in result.warnings)


def test_scene_redo_with_no_saved_outline_drafts_one(tmp_path):
    root = _breakdown_two_scenes(tmp_path)
    film = _load_film(root)
    (root / "brain/breakdown/outline.json").unlink()

    drafter2 = FakeDrafter(outline=OUTLINE_DATA, scenes=SCENES_DATA)
    result = run_breakdown(root, film, drafter2, mode="scenes", only_scene="s01")

    assert result.ok
    assert drafter2.calls == [("outline", "-", "-"), ("scene_shots", "s01", "call")]


# ---------------------------------------------------------------------------
# BreakdownResult / warnings
# ---------------------------------------------------------------------------


def test_breakdown_result_ok_true_only_when_assembled():
    assembled = AssembleResult(written=[], kept=[], removed=[], new_characters=[], new_locations=[], style_written=False)
    ok_result = BreakdownResult(mode="scenes", pace="normal", outline=None, scenes=[], assembled=assembled, warnings=[])
    not_ok = BreakdownResult(mode="scenes", pace="normal", outline=None, scenes=[], assembled=None, warnings=[])
    assert ok_result.ok is True
    assert not_ok.ok is False


def test_result_warnings_include_drafter_warnings(tmp_path):
    root = _project_with_script(tmp_path)
    film = _load_film(root)
    drafter = FakeDrafter(outline=OUTLINE_DATA, scenes=SCENES_DATA)
    drafter.warnings.append("agent permission denied: write /etc")

    result = run_breakdown(root, film, drafter, mode="scenes")

    assert "agent permission denied: write /etc" in result.warnings


def test_outline_coverage_warning_reaches_result(tmp_path):
    root = _project_with_script(tmp_path, script=GAPPY_SCRIPT)
    film = _load_film(root)
    scenes = {
        "kitchen": [[{"action": "Mira waves", "duration": 3}]],
        "hall": [[{"action": "Theo walks in", "duration": 3}]],
    }
    drafter = FakeDrafter(outline=GAPPY_OUTLINE, scenes=scenes)

    result = run_breakdown(root, film, drafter, mode="scenes")

    assert result.ok
    assert any("5" in w for w in result.warnings)


def test_resumed_run_reports_the_saved_outline_warnings(tmp_path):
    root = _project_with_script(tmp_path, script=GAPPY_SCRIPT)
    film = _load_film(root)
    scenes = {
        "kitchen": [[{"action": "Mira waves", "duration": 3}]],
        "hall": [[{"action": "Theo walks in", "duration": 3}]],
    }
    first = run_breakdown(root, film, FakeDrafter(outline=GAPPY_OUTLINE, scenes=scenes), mode="scenes")
    assert any("5" in w for w in first.warnings)

    (root / "shots.yaml").write_text(yaml.safe_dump([]))
    drafter2 = FakeDrafter(outline=GAPPY_OUTLINE, scenes=scenes)
    second = run_breakdown(root, film, drafter2, mode="scenes")

    # Full reuse -- the outline itself is never re-asked -- yet its saved
    # coverage warning still comes back.
    assert drafter2.calls == []
    assert any("5" in w for w in second.warnings)
