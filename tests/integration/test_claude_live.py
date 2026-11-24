"""Live check of the real reviewer path: ClaudeBrain -> ClaudeRunner -> the
headless `claude` CLI -> a schema-valid Review. Every other brain test uses a
fake/stub runner; this is the one place that proves the real path works.

Opt-in only (pytest.mark.claude, deselected by default via addopts). Skipped
outright if the `claude` CLI is not on PATH. Uses real plan quota.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from filmkit.brain import Review
from filmkit.brain.claude import ClaudeBrain
from filmkit.brain.runner import ClaudeRunner
from filmkit.models import BrainConfig, Character, Film, Shot, Style, TakeRecord
from filmkit.project import Project

pytestmark = pytest.mark.claude

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "brain"


def _build_project(root: Path) -> tuple[Project, Shot, TakeRecord]:
    root.mkdir(parents=True, exist_ok=True)

    ref_dir = root / "bible/characters/circle/refs"
    ref_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy(FIXTURES / "ref.png", ref_dir / "ref.png")

    shot = Shot(
        id="s01_sh01",
        scene="s01",
        duration=2,
        characters=["circle"],
        action="A single red circle sits still in the middle of the frame",
    )

    project = Project(
        root=root,
        film=Film(title="Live Check", keyframe_template="x", video_template="x"),
        style=Style(preamble="flat 2D animation, bold outlines, plain white background"),
        characters={
            "circle": Character(
                name="Circle", description="a single red circle", tokens="a single red circle"
            )
        },
        locations={},
        shots=[shot],
    )

    take_dir = project.take_dir(shot.id, "keyframe")
    shutil.copy(FIXTURES / "take.png", take_dir / "take.png")
    take = TakeRecord(
        take_id="k001", shot_id=shot.id, outcome="ok", file="take.png", prompt="a rendered keyframe"
    )
    project.write_take(take)

    return project, shot, take


def test_review_keyframe_flags_the_duplicated_circle(tmp_path):
    if shutil.which("claude") is None:
        pytest.skip("claude CLI not on PATH")

    project, shot, take = _build_project(tmp_path / "project")
    config = BrainConfig()
    runner = ClaudeRunner(
        model=config.model,
        timeout_s=config.call_timeout_s,
        log_dir=project.root / "brain" / "log",
        add_dirs=[project.root.resolve()],
    )
    brain = ClaudeBrain(runner, config)

    review = brain.review_keyframe(project, shot, take)

    assert isinstance(review, Review)
    assert review.shot_id == shot.id
    assert review.take_id == take.take_id
    assert set(review.checks) >= {"identity", "cast", "action", "style", "artifacts", "continuity"}

    mentions_duplicate = any(
        "two" in p.what.lower() or "duplicat" in p.what.lower() for p in review.problems
    )
    assert not review.checks["cast"].ok or mentions_duplicate, (
        "expected the reviewer to flag the duplicated circle via checks['cast'] or a "
        f"two/duplicate problem; got checks={review.checks!r} problems={review.problems!r}"
    )

    print(f"\nlive claude call stats: {runner.stats!r}")
    print(f"verdict={review.verdict!r} summary={review.summary!r}")
    for problem in review.problems:
        print(f"  {problem.severity}: {problem.what}")
