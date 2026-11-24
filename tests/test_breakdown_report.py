from pathlib import Path

import yaml

from filmkit.breakdown.assemble import AssembleResult
from filmkit.breakdown.draft import DrafterError, Outline, SceneDraft, ShotDraft
from filmkit.breakdown.estimate import estimate, fmt_minutes
from filmkit.breakdown.fake import FakeDrafter
from filmkit.breakdown.report import scene_estimates, write_breakdown_report
from filmkit.breakdown.run import BreakdownResult, SceneResult, run_breakdown
from filmkit.models import Film, RenderMinutes
from filmkit.scaffold import init_project

# Same two-scene script/outline shape as tests/test_breakdown_run.py.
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
OUTLINE_DATA = {
    "scenes": [
        {"id": "kitchen", "heading": "Kitchen", "summary": "Mira says goodbye.", "script_span": [1, 4]},
        {"id": "hall", "heading": "Hall", "script_span": [5, 9]},
    ]
}
SCENES_DATA = {
    "kitchen": [[{"action": "Mira waves", "duration": 3}]],
    "hall": [[{"action": "Theo walks in", "duration": 3}]],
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
# scene_estimates
# ---------------------------------------------------------------------------


def test_scene_estimates_covers_drafted_and_reused_only():
    minutes = RenderMinutes()
    scenes = [
        SceneResult(
            scene=SceneDraft(id="s01", script_span=(1, 1)),
            shots=[ShotDraft(scene="s01", duration=3, action="a")],
            status="drafted",
        ),
        SceneResult(
            scene=SceneDraft(id="s02", script_span=(2, 2)),
            shots=[ShotDraft(scene="s02", duration=2, action="b")],
            status="reused",
        ),
        SceneResult(
            scene=SceneDraft(id="s03", script_span=(3, 3)),
            shots=[],
            status="failed",
            reason="broke",
        ),
    ]
    result = BreakdownResult(mode="scenes", pace="normal", outline=None, scenes=scenes, assembled=None, warnings=[])

    out = scene_estimates(result, minutes)

    assert [scene_id for scene_id, _ in out] == ["s01", "s02"]
    assert out[0][1] == estimate([3], minutes)
    assert out[1][1] == estimate([2], minutes)


# ---------------------------------------------------------------------------
# write_breakdown_report: happy path / totals
# ---------------------------------------------------------------------------


def test_totals_match_the_estimate(tmp_path):
    root = _project_with_script(tmp_path)
    film = _load_film(root)
    drafter = FakeDrafter(outline=OUTLINE_DATA, scenes=SCENES_DATA)
    result = run_breakdown(root, film, drafter, mode="scenes")
    assert result.ok

    path = write_breakdown_report(root, film, result)
    text = path.read_text()

    expected = estimate([3.0, 3.0], film.breakdown.render_minutes)
    assert path == root / "export" / "breakdown_report.md"
    assert f"Shots: {expected.shots}" in text
    assert "Screen time: 0:06" in text
    assert f"Estimated render time: {fmt_minutes(expected.render_min)}" in text
    assert "Estimate covers one keyframe and one video take per shot; retakes are extra." in text
    assert "# Breakdown — Untitled Film" in text
    assert "Outcome: written" in text
    assert "## s01 — Kitchen" in text
    assert "Mira says goodbye." in text
    assert "## s02 — Hall" in text
    # final ids come from assembled.written, mapped positionally
    assert "| s01_sh01 | 3 |" in text
    assert "| s02_sh01 | 3 |" in text


def test_usage_line_included_when_given(tmp_path):
    root = _project_with_script(tmp_path)
    film = _load_film(root)
    result = run_breakdown(root, film, FakeDrafter(outline=OUTLINE_DATA, scenes=SCENES_DATA), mode="scenes")

    text = write_breakdown_report(root, film, result, usage_line="4 call(s), 812 tokens, $0.01").read_text()

    assert "Usage: 4 call(s), 812 tokens, $0.01" in text


def test_usage_line_omitted_when_not_given(tmp_path):
    root = _project_with_script(tmp_path)
    film = _load_film(root)
    result = run_breakdown(root, film, FakeDrafter(outline=OUTLINE_DATA, scenes=SCENES_DATA), mode="scenes")

    text = write_breakdown_report(root, film, result).read_text()

    assert "Usage:" not in text


# ---------------------------------------------------------------------------
# failed scene
# ---------------------------------------------------------------------------


def test_failed_scene_shows_reason_and_not_written(tmp_path):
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
    assert not result.ok
    reason = result.scenes[1].reason
    assert reason

    text = write_breakdown_report(root, film, result).read_text()

    assert "not written" in text
    assert "s02" in text
    assert f"Status: failed: {reason}" in text
    # the successfully-drafted scene still gets its own section
    assert "## s01 — Kitchen" in text


def test_stopped_run_uses_stop_message(tmp_path):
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
    assert not result.ok

    text = write_breakdown_report(root, film, result).read_text()

    assert "not written" in text
    assert "brain is down" in text


def test_outline_level_failure_uses_warning_message(tmp_path):
    root = _project_with_script(tmp_path)
    film = _load_film(root)
    drafter = FakeDrafter(error=DrafterError("bad outline call", unavailable=False), error_after=1)
    result = run_breakdown(root, film, drafter, mode="scenes")
    assert result.outline is None
    assert not result.ok
    assert result.warnings == ["bad outline call"]

    text = write_breakdown_report(root, film, result).read_text()

    assert "not written" in text
    assert "bad outline call" in text


# ---------------------------------------------------------------------------
# next steps
# ---------------------------------------------------------------------------


def test_next_steps_after_a_written_run_only_repace_one_scene(tmp_path):
    root = _project_with_script(tmp_path)
    film = _load_film(root)
    result = run_breakdown(root, film, FakeDrafter(outline=OUTLINE_DATA, scenes=SCENES_DATA), mode="scenes")
    assert result.ok

    next_steps = write_breakdown_report(root, film, result).read_text().split("## Next steps")[1]

    assert "acs film validate" in next_steps
    assert "acs film sheets draw" in next_steps
    # shots.yaml now exists, so a new pace is only ever offered for one scene
    assert "--pace" in next_steps
    assert next_steps.count("--pace") == next_steps.count("--scene sNN --pace")
    # and a redraft says what it replaces
    assert "planned" in next_steps and "hand edits" in next_steps


def test_next_steps_after_nothing_was_written_say_what_to_fix(tmp_path):
    root = _project_with_script(tmp_path)
    film = _load_film(root)
    drafter = FakeDrafter(error=DrafterError("bad outline call", unavailable=False), error_after=1)
    result = run_breakdown(root, film, drafter, mode="scenes")
    assert not result.ok

    next_steps = write_breakdown_report(root, film, result).read_text().split("## Next steps")[1]

    assert "check the assembled shot list" not in next_steps
    assert "Nothing was written" in next_steps
    assert "run `acs film breakdown` again" in next_steps


# ---------------------------------------------------------------------------
# dialogue escaping
# ---------------------------------------------------------------------------


def test_dialogue_cell_with_pipe_is_escaped(tmp_path):
    root = _project_with_script(tmp_path)
    film = _load_film(root)
    scenes = {
        "kitchen": [[{"action": "Mira waves", "duration": 3}]],
        "hall": [[{
            "action": "Theo speaks",
            "duration": 3,
            "dialogue": "THEO: Yes | no,\nmaybe.",
        }]],
    }
    drafter = FakeDrafter(outline=OUTLINE_DATA, scenes=scenes)
    result = run_breakdown(root, film, drafter, mode="scenes")
    assert result.ok

    text = write_breakdown_report(root, film, result).read_text()

    assert "THEO: Yes \\| no, maybe." in text
    # the raw, unescaped form must not appear (it would break the table)
    assert "THEO: Yes | no," not in text
    # the table row still has its 7 columns (8 delimiter pipes) plus the one
    # escaped pipe carried inside the dialogue cell's text (9 total).
    row = next(line for line in text.splitlines() if line.startswith("| s02_sh01"))
    assert row.count("|") == 9


# ---------------------------------------------------------------------------
# scene redo: kept / replaced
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


def test_kept_and_replaced_lines_for_a_scene_redo(make_project):
    root = make_project()
    _touch_take_sidecar(root, "s01_sh01")
    film = _load_film(root)
    drafter = _redo_drafter()

    result = run_breakdown(root, film, drafter, mode="scenes", only_scene="s01")
    assert result.ok
    assert result.assembled.kept == ["s01_sh01"]
    assert result.assembled.removed == ["s01_sh02"]
    assert result.assembled.written == ["s01_sh03"]

    text = write_breakdown_report(root, film, result).read_text()

    assert "Kept: s01_sh01" in text
    assert "Replaced: s01_sh02" in text
    assert "| s01_sh03 | 3 |" in text
    # only the redone scene gets a section
    assert text.count("## s01") == 1
    assert "## s02" not in text


def test_no_kept_replaced_lines_on_a_whole_film_run(tmp_path):
    root = _project_with_script(tmp_path)
    film = _load_film(root)
    result = run_breakdown(root, film, FakeDrafter(outline=OUTLINE_DATA, scenes=SCENES_DATA), mode="scenes")
    assert result.ok

    text = write_breakdown_report(root, film, result).read_text()

    assert "Kept:" not in text
    assert "Replaced:" not in text


# ---------------------------------------------------------------------------
# new bible entries
# ---------------------------------------------------------------------------


def test_new_bible_entries_listed_with_tokens(tmp_path):
    root = _project_with_script(tmp_path)
    film = _load_film(root)
    outline_data = {
        "scenes": [{"id": "s01", "heading": "Cottage", "script_span": [1, 9]}],
        "characters": [{"id": "mira", "name": "Mira", "tokens": "Mira, red scarf"}],
        "locations": [{"id": "cottage", "name": "Cottage", "tokens": "a small cottage"}],
    }
    scenes = {
        "s01": [[{"action": "Mira waves", "duration": 3, "characters": ["mira"], "location": "cottage"}]]
    }
    drafter = FakeDrafter(outline=outline_data, scenes=scenes)
    result = run_breakdown(root, film, drafter, mode="scenes")
    assert result.ok
    assert result.assembled.new_characters == ["mira"]
    assert result.assembled.new_locations == ["cottage"]

    text = write_breakdown_report(root, film, result).read_text()

    assert "## New bible entries" in text
    assert "character `mira`: Mira, red scarf" in text
    assert "location `cottage`: a small cottage" in text
    assert ("run `acs film sheets draw` to draw reference sheets (or add your own images under bible/…/refs/). "
            "Characters need one before keyframes.") in text


def test_new_bible_entries_section_omitted_when_none(tmp_path):
    root = _project_with_script(tmp_path)
    film = _load_film(root)
    result = run_breakdown(root, film, FakeDrafter(outline=OUTLINE_DATA, scenes=SCENES_DATA), mode="scenes")
    assert result.ok
    assert result.assembled.new_characters == []
    assert result.assembled.new_locations == []

    text = write_breakdown_report(root, film, result).read_text()

    assert "New bible entries" not in text


# ---------------------------------------------------------------------------
# determinism
# ---------------------------------------------------------------------------


def test_regenerating_with_same_inputs_is_byte_identical(tmp_path):
    root = _project_with_script(tmp_path)
    film = _load_film(root)
    result = run_breakdown(root, film, FakeDrafter(outline=OUTLINE_DATA, scenes=SCENES_DATA), mode="scenes")

    path = write_breakdown_report(root, film, result, usage_line="1 call(s)")
    first = path.read_text()
    path = write_breakdown_report(root, film, result, usage_line="1 call(s)")
    second = path.read_text()

    assert first == second


# ---------------------------------------------------------------------------
# outline is None (failed before outlining)
# ---------------------------------------------------------------------------


def test_works_when_outline_is_none(tmp_path):
    result = BreakdownResult(
        mode="single",
        pace="normal",
        outline=None,
        scenes=[],
        assembled=None,
        warnings=["missing file: script.md"],
        stopped=None,
    )
    film = Film(title="Untitled Film", keyframe_template="fake_image", video_template="fake_video")

    path = write_breakdown_report(tmp_path, film, result)
    text = path.read_text()

    assert "not written" in text
    assert "missing file: script.md" in text
    assert "Shots: 0" in text
    assert "Screen time: 0:00" in text
    assert "Estimated render time: 0 min" in text
    assert "New bible entries" not in text
