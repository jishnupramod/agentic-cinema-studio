import time

import pytest

from filmkit.models import Status
from filmkit.project import Project
from filmkit.stages import FILM_COMMANDS
from filmkit.stages import stages as film_stage_list
from storykit.project import StoryProject
from storykit.stages import STORY_COMMANDS
from storykit.stages import stages as story_stage_list
from studio.jobs import JOB_TABLE, Job
from studio.views.stages import APPROVE_JOBS, COMMAND_JOBS, STAGE_JOBS

from ..conftest import build_project
from .helpers import snapshot
from .test_projects import make_story


def fresh_film(root):
    build_project(root)
    (root / "shots.yaml").write_text("[]\n")
    return root


def keyframe_review_film(root):
    build_project(root)
    p = Project.load(root)
    for s in p.shots:
        p.update_shot(s.id, lambda s: setattr(s, "status", Status.keyframe_ready))
    return root


class StubRunner:
    def __init__(self, jobs):
        self._jobs = jobs

    def jobs(self):
        return self._jobs


def job(kind, project=("film", "cottage"), state="done", created=1.0, **kw):
    return Job(id=f"j{kind}{created}", kind=kind, project={"kind": project[0], "name": project[1]}, target={},
               label=kind, argv=[], state=state, created=created, **kw)


def test_command_jobs_cover_every_library_command():
    for cmd in (*FILM_COMMANDS, *STORY_COMMANDS):
        assert cmd in COMMAND_JOBS, cmd
    for cmd, (kind, preset) in COMMAND_JOBS.items():
        spec = JOB_TABLE[kind]
        assert spec.project_kind == ("film" if cmd.startswith("acs film") else "story")
        for name, value in preset.items():
            assert value in spec.options[name]
    for kind in APPROVE_JOBS.values():
        assert kind in JOB_TABLE


def test_film_stages_view(studio_root, client):
    fresh_film(studio_root / "films" / "new")
    v = client.get("/api/films/new/stages").json()
    row = v["stages"][0]
    assert row["id"] == "breakdown" and row["state"] == "ready" and row["job"] == "film.breakdown"
    assert {o["name"] for o in row["options"]} >= {"mode", "pace"}
    assert all(o["default"] == o["values"][0] for o in row["options"])
    assert row["approve_job"] is None and row["running"] is False and row["last_job"] is None
    assert v["next"]["stage"] == "breakdown" and v["next"]["label"] == "Breakdown"
    assert v["next"]["job"] == "film.breakdown" and v["next"]["needs_you"] is False and v["chain"] is None

    keyframe_review_film(studio_root / "films" / "cottage")
    v = client.get("/api/films/cottage/stages").json()
    rows = {r["id"]: r for r in v["stages"]}
    assert rows["keyframes"]["state"] == "needs_you" and rows["keyframes"]["job"] is None
    assert rows["keyframes"]["approve_job"] == "film.approve_recommended"
    assert rows["breakdown"]["approve_job"] is None
    assert v["next"]["stage"] == "keyframes" and v["next"]["needs_you"] is True
    assert v["next"]["job"] is None and v["next"]["approve_job"] == "film.approve_recommended"


def test_story_stages_view(studio_root, client):
    make_story(studio_root / "stories" / "fall")
    (studio_root / "stories" / "fall" / "script.md").write_text("# changed\n")
    v = client.get("/api/stories/fall/stages").json()
    rows = {r["id"]: r for r in v["stages"]}
    assert rows["board"]["state"] == "ready" and rows["board"]["job"] == "story.board"
    assert rows["board"]["job_options"] == {"mode": "keep"}
    assert rows["board"]["options"] == [{"name": "mode", "values": ["keep", "fresh"], "default": "keep"}]
    assert all(r["approve_job"] is None for r in v["stages"])
    assert v["next"]["stage"] == "board" and v["next"]["label"] == rows["board"]["label"]
    assert v["next"]["job_options"] == {"mode": "keep"}


def test_running_and_last_job(studio_root, make_client):
    fresh_film(studio_root / "films" / "cottage")
    jobs = [
        job("film.breakdown", state="done", created=1.0),
        job("film.breakdown", state="running", created=2.0),
        job("film.breakdown", project=("film", "other"), state="queued", created=9.0),
        job("film.preview", state="done", created=3.0),
    ]
    c = make_client(runner=StubRunner(jobs))
    rows = {r["id"]: r for r in c.get("/api/films/cottage/stages").json()["stages"]}
    assert rows["breakdown"]["running"] is True
    assert rows["breakdown"]["last_job"]["created"] == 2.0 and rows["breakdown"]["last_job"]["state"] == "running"
    assert rows["sheets"]["running"] is False and rows["sheets"]["last_job"] is None
    c2 = make_client(runner=StubRunner([job("film.breakdown", state="failed", created=5.0)]))
    r = c2.get("/api/films/cottage/stages").json()["stages"][0]
    assert r["running"] is False and r["last_job"]["state"] == "failed"


def test_stage_jobs_cover_every_stage_job(studio_root):
    film_ids = [s.id for s in film_stage_list(Project.load(fresh_film(studio_root / "f")))]
    story_ids = [s.id for s in story_stage_list(StoryProject.load(make_story(studio_root / "s")))]
    assert list(STAGE_JOBS["film"]) == film_ids and list(STAGE_JOBS["story"]) == story_ids
    for cmd, (kind, _) in COMMAND_JOBS.items():
        pk = "film" if cmd.startswith("acs film") else "story"
        assert any(kind in kinds for kinds in STAGE_JOBS[pk].values()), kind
    for stage, kind in APPROVE_JOBS.items():
        assert kind in STAGE_JOBS["film"][stage]
    for pk, table in STAGE_JOBS.items():
        for kinds in table.values():
            assert all(JOB_TABLE[k].project_kind == pk for k in kinds)


def test_running_and_last_job_do_not_depend_on_the_command(studio_root, make_client):
    keyframe_review_film(studio_root / "films" / "cottage")
    jobs = [job("film.breakdown", state="done", created=1.0),
            job("film.direct_keyframes", state="running", created=2.0)]
    c = make_client(runner=StubRunner(jobs))
    rows = {r["id"]: r for r in c.get("/api/films/cottage/stages").json()["stages"]}
    # a done row (no command) still shows its last run
    assert rows["breakdown"]["state"] == "done" and rows["breakdown"]["job"] is None
    assert rows["breakdown"]["running"] is False and rows["breakdown"]["last_job"]["kind"] == "film.breakdown"
    # a row that flipped to needs_you while its job runs still shows running
    assert rows["keyframes"]["state"] == "needs_you" and rows["keyframes"]["job"] is None
    assert rows["keyframes"]["running"] is True
    assert rows["keyframes"]["last_job"]["kind"] == "film.direct_keyframes"
    assert rows["videos"]["running"] is False and rows["videos"]["last_job"] is None


def test_projects_list_has_next(studio_root, client):
    fresh_film(studio_root / "films" / "a")
    keyframe_review_film(studio_root / "films" / "b")
    make_story(studio_root / "stories" / "fall")
    (studio_root / "films" / "broken").mkdir()
    (studio_root / "films" / "broken" / "film.yaml").write_text(": : bad\n[")
    rows = {r["name"]: r for r in client.get("/api/projects").json()}
    assert rows["a"]["next"] == "Next: Breakdown"
    assert rows["b"]["next"] == "Needs you: Keyframes"
    assert rows["fall"]["next"].split(":")[0] in ("Next", "Needs you", "Blocked")
    assert rows["broken"]["status_line"].startswith("cannot load") and rows["broken"]["next"] == ""


def test_stage_views_never_write(studio_root, client):
    keyframe_review_film(studio_root / "films" / "cottage")
    make_story(studio_root / "stories" / "fall")
    before = snapshot(studio_root)
    assert client.get("/api/films/cottage/stages").status_code == 200
    assert client.get("/api/stories/fall/stages").status_code == 200
    assert client.get("/api/projects").status_code == 200
    assert snapshot(studio_root) == before


@pytest.mark.parametrize("path", ["/api/films/nope/stages", "/api/stories/nope/stages"])
def test_unknown_project_404(client, path):
    assert client.get(path).status_code == 404
