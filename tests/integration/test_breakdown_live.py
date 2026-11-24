"""Live check of the real script-breakdown path: `run_breakdown` -> `ClaudeDrafter`
-> `ClaudeRunner` -> the headless `claude` CLI -> schema-valid scenes and shots.
Every other breakdown test uses a `FakeDrafter`; this is the one place that
proves the real path works end to end.

Opt-in only (pytest.mark.claude, deselected by default via addopts). Skipped
outright if the `claude` CLI is not on PATH. Uses real plan quota.
"""

from __future__ import annotations

import shutil

import pytest

from filmkit.brain.breakdown import ClaudeDrafter
from filmkit.brain.runner import ClaudeRunner
from filmkit.breakdown.run import run_breakdown
from filmkit.project import Project, load_film
from filmkit.scaffold import init_project

pytestmark = pytest.mark.claude

# Ten lines, two scenes: a heading-formatted scene with one line of dialogue,
# then a prose paragraph with no heading (the drafter must infer the scene break).
SCRIPT = "\n".join(
    [
        "INT. KITCHEN - MORNING",
        "",
        "Mira stares at the empty coffee pot and sighs.",
        "",
        "MIRA",
        "There's never any coffee in this house.",
        "",
        "Outside in the garden, morning light spills over the grass. Theo kneels",
        "beside a wilted sunflower, checking its soil and worrying whether it will",
        "survive the week.",
    ]
)


def test_run_breakdown_single_mode_with_real_claude_cli(tmp_path):
    if shutil.which("claude") is None:
        pytest.skip("claude CLI not on PATH")

    root = tmp_path / "film"
    init_project(root, blank=True)
    (root / "script.md").write_text(SCRIPT)
    film = load_film(root)

    # Built the same way `filmkit.cli.make_drafter` builds the production drafter.
    runner = ClaudeRunner(
        model=film.brain.model,
        timeout_s=film.brain.call_timeout_s,
        log_dir=root / "brain/breakdown/log",
        add_dirs=[root],
        effort=film.brain.effort,
    )
    drafter = ClaudeDrafter(runner, film.breakdown, root / "brain/breakdown/staging")

    result = run_breakdown(root, film, drafter, mode="single")

    assert result.ok, (
        f"breakdown did not complete: stopped={result.stopped!r} warnings={result.warnings!r}"
    )
    assert len(result.scenes) >= 2

    all_shots = [shot for scene in result.scenes for shot in scene.shots]
    assert all_shots, "expected at least one shot"
    for shot in all_shots:
        assert film.breakdown.min_shot_s <= shot.duration <= film.breakdown.max_shot_s

    assert any(shot.dialogue for shot in all_shots), "expected at least one shot with dialogue"

    # A blank project's new character/location stubs have no reference images yet,
    # so `project.validate()` would report them missing; `Project.load` succeeding
    # is what proves the breakdown wrote a project the rest of the pipeline can load.
    project = Project.load(root)
    assert project.shots

    print(f"\nlive claude call stats: {runner.stats!r}")
    for scene_result in result.scenes:
        scene = scene_result.scene
        print(f"scene {scene.id} ({scene.heading!r}): {scene_result.status}")
        for shot in scene_result.shots:
            print(
                f"  {shot.duration:.1f}s chars={shot.characters} loc={shot.location!r} "
                f"start_from={shot.start_from} action={shot.action!r} camera={shot.camera!r} "
                f"dialogue={shot.dialogue!r}"
            )
