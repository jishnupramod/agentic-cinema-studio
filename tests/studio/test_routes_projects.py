"""The project list's poster fields: a story's beats and minutes, and whether a project is waiting on the user."""
from filmkit.stages import NextStep

from ..conftest import build_project
from .test_projects import make_story


def _rows(client):
    return {r["name"]: r for r in client.get("/api/projects").json()}


def test_story_summary_has_beats_and_minutes(studio_root, client):
    make_story(studio_root / "stories" / "fall", "The Fall")
    build_project(studio_root / "films" / "cottage")
    rows = _rows(client)
    assert rows["fall"]["beats"] == 2 and rows["fall"]["minutes"] == 5
    assert rows["cottage"]["minutes"] is None and rows["cottage"]["beats"] is None


def test_needs_you_follows_the_next_step(studio_root, client, monkeypatch):
    import storykit.stages
    make_story(studio_root / "stories" / "fall")
    monkeypatch.setattr(storykit.stages, "next_step", lambda p: NextStep("images", None, "pick", True))
    row = _rows(client)["fall"]
    assert row["needs_you"] is True and row["next"].startswith("Needs you: ")
    monkeypatch.setattr(storykit.stages, "next_step", lambda p: NextStep("images", "acs story images", "go", False))
    row = _rows(client)["fall"]
    assert row["needs_you"] is False and row["next"].startswith("Next: ")


def test_broken_project_does_not_need_you(studio_root, client):
    bad = studio_root / "stories" / "bad"
    bad.mkdir()
    (bad / "story.yaml").write_text("- not a mapping")
    row = _rows(client)["bad"]
    assert row["needs_you"] is False and row["minutes"] is None and row["beats"] is None
