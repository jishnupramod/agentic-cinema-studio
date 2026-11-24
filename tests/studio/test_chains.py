import json
import sys
import time

import pytest

from studio.chains import Chain, ChainConflict, ChainManager, ChainStep
from studio.jobs import Job, JobRunner
from studio.projects import NotFound

from ..conftest import build_project
from .test_projects import make_story
from .test_views_stages import fresh_film, keyframe_review_film

FILM = {"kind": "film", "name": "cottage"}


def ready(command, stage="keyframes"):
    return ChainStep(stage=stage, label=stage.title(), command=command, why="go on", needs_you=False)


def needs(stage="keyframes", why="2 shots wait for your pick"):
    return ChainStep(stage=stage, label=stage.title(), command=None, why=why, needs_you=True)


DONE = ChainStep(stage=None, label=None, command=None, why="all done", needs_you=False)


class Steps:
    """A next-step provider whose answer the test sets (an exception instance is raised)."""

    def __init__(self, now):
        self.now, self.calls = now, []

    def __call__(self, kind, name):
        self.calls.append((kind, name))
        if isinstance(self.now, Exception):
            raise self.now
        return self.now


class FakeRunner:
    def __init__(self):
        self.submitted: list[Job] = []
        self.on_change = None

    def submit(self, job):
        job = job.model_copy(update={"state": "queued"})
        self.submitted.append(job)
        return job.model_copy()

    def jobs(self):
        return [j.model_copy() for j in reversed(self.submitted)]

    def get(self, job_id):
        return next(j for j in self.submitted if j.id == job_id).model_copy()

    def cancel(self, job_id):
        i = next(i for i, j in enumerate(self.submitted) if j.id == job_id)
        if self.submitted[i].state == "queued":
            self.submitted[i] = self.submitted[i].model_copy(update={"state": "cancelled"})
        return self.submitted[i].model_copy()

    def running_targets(self, kind, name):
        return set()


def ended(job, state="done", error=None):
    return job.model_copy(update={"state": state, "error": error, "exit_code": 0 if state == "done" else 1})


@pytest.fixture
def film(studio_root):
    build_project(studio_root / "films" / "cottage")
    return studio_root


def manager(root, steps, published=None):
    runner = FakeRunner()
    pub = (lambda e, d: published.append((e, d))) if published is not None else (lambda e, d: None)
    return ChainManager(root, runner, pub, next_for=steps), runner


def stored(root):
    return json.loads((root / ".studio" / "chains.json").read_text())


# --- the chain logic ---------------------------------------------------------------------------------------------

def test_start_queues_the_next_stage_job(film):
    steps = Steps(ready("acs film direct keyframes"))
    m, runner = manager(film, steps)
    assert not (film / ".studio" / "chains.json").exists()      # created only on the first write
    chain = m.start("film", "cottage")
    assert [j.kind for j in runner.submitted] == ["film.direct_keyframes"]
    job = runner.submitted[0]
    assert job.project == FILM
    assert chain.state == "running" and chain.job_id == job.id and chain.project == FILM
    assert chain.last_command == "acs film direct keyframes" and chain.step == "Keyframes"
    assert chain.history == [{"command": "acs film direct keyframes", "job_id": job.id, "state": "queued"}]
    assert m.is_running("film", "cottage") and not m.is_running("film", "other")
    assert m.get("film", "cottage") == chain and m.get("story", "cottage") is None
    assert stored(film) == [chain.model_dump()]


def test_start_maps_command_options(studio_root):
    make_story(studio_root / "stories" / "fall")
    m, runner = manager(studio_root, Steps(ready("acs story board", stage="board")))
    m.start("story", "fall")
    assert runner.submitted[0].kind == "story.board" and runner.submitted[0].options == {"mode": "keep"}


def test_success_queues_the_following_step(film):
    steps = Steps(ready("acs film direct keyframes"))
    m, runner = manager(film, steps)
    m.start("film", "cottage")
    steps.now = ready("acs film direct videos", stage="videos")
    m.on_job_change(ended(runner.submitted[0]))
    assert [j.kind for j in runner.submitted] == ["film.direct_keyframes", "film.direct_videos"]
    chain = m.get("film", "cottage")
    assert chain.state == "running" and chain.job_id == runner.submitted[1].id and chain.step == "Videos"
    assert chain.last_command == "acs film direct videos"
    assert [h["state"] for h in chain.history] == ["done", "queued"]
    # a different command of the same stage is progress, not a loop
    steps.now = ready("acs film sound plan", stage="sound")
    m.on_job_change(ended(runner.submitted[1]))
    steps.now = ready("acs film sound make", stage="sound")
    m.on_job_change(ended(runner.submitted[2]))
    assert [j.kind for j in runner.submitted][2:] == ["film.sound_plan", "film.sound_make"]
    assert m.get("film", "cottage").state == "running"
    assert stored(film)[0]["job_id"] == runner.submitted[3].id


def test_changes_of_other_jobs_are_ignored(film):
    steps = Steps(ready("acs film direct keyframes"))
    m, runner = manager(film, steps)
    m.start("film", "cottage")
    job = runner.submitted[0]
    m.on_job_change(job.model_copy(update={"state": "running"}))          # not final
    m.on_job_change(ended(job.model_copy(update={"id": "jother"})))       # not the chain's job
    m.on_job_change(ended(job.model_copy(update={"project": {"kind": "film", "name": "else"}})))
    assert len(runner.submitted) == 1 and m.get("film", "cottage").state == "running"


def test_needs_you_makes_the_chain_wait(film):
    m, runner = manager(film, Steps(needs()))
    chain = m.start("film", "cottage")
    assert chain.state == "waiting" and chain.reason == "2 shots wait for your pick" and chain.job_id is None
    assert chain.step == "Keyframes" and runner.submitted == []
    assert not m.is_running("film", "cottage")

    steps = Steps(ready("acs film direct keyframes"))
    m, runner = manager(film, steps)
    m.start("film", "cottage")
    steps.now = needs(why="pick the takes")
    m.on_job_change(ended(runner.submitted[0]))
    chain = m.get("film", "cottage")
    assert chain.state == "waiting" and chain.reason == "pick the takes" and len(runner.submitted) == 1


def test_failure_and_cancel_end_the_chain(film):
    steps = Steps(ready("acs film direct keyframes"))
    m, runner = manager(film, steps)
    m.start("film", "cottage")
    runner.submitted[0] = ended(runner.submitted[0], "failed", error="ComfyUI is not running")
    m.on_job_change(runner.submitted[0])
    chain = m.get("film", "cottage")
    assert chain.state == "failed" and chain.reason == "ComfyUI is not running"
    assert chain.history[-1]["state"] == "failed" and len(runner.submitted) == 1

    m.start("film", "cottage")
    m.on_job_change(ended(runner.submitted[1], "cancelled"))
    chain = m.get("film", "cottage")
    assert chain.state == "stopped" and chain.reason and len(runner.submitted) == 2
    assert chain.history == [{"command": "acs film direct keyframes", "job_id": runner.submitted[1].id,
                              "state": "cancelled"}]        # a new start begins a fresh history


def test_stop_lets_the_job_finish_then_stops(film):
    steps = Steps(ready("acs film direct keyframes"))
    m, runner = manager(film, steps)
    m.start("film", "cottage")
    runner.submitted[0] = runner.submitted[0].model_copy(update={"state": "running"})
    chain = m.stop("film", "cottage")
    assert chain.stop_requested is True and chain.state == "running"     # the job is not killed
    assert runner.submitted[0].state == "running"
    steps.now = ready("acs film direct videos", stage="videos")
    m.on_job_change(ended(runner.submitted[0]))
    chain = m.get("film", "cottage")
    assert chain.state == "stopped" and chain.reason == "stopped by you" and len(runner.submitted) == 1
    with pytest.raises(NotFound):
        m.stop("film", "nothing-here")


def test_stop_cancels_a_job_still_queued(film):
    published = []
    steps = Steps(ready("acs film direct keyframes"))
    m, runner = manager(film, steps, published)
    runner.on_change = m.on_job_change
    m.start("film", "cottage")
    chain = m.stop("film", "cottage")
    assert chain.state == "stopped" and chain.reason == "stopped by you"
    assert runner.submitted[0].state == "cancelled" and len(runner.submitted) == 1
    assert chain.history[-1]["state"] == "cancelled"
    assert stored(film)[0]["state"] == "stopped"
    assert published[-1][1]["state"] == "stopped"
    assert not m.is_running("film", "cottage")


def test_start_refused_while_a_stage_job_is_pending(film):
    steps = Steps(ready("acs film direct keyframes"))
    m, runner = manager(film, steps)
    for state in ("queued", "running"):
        runner.submitted = [Job(id="j1", kind="film.direct_videos", project=FILM, target={}, label="x",
                                argv=[], state=state, created=1.0)]
        with pytest.raises(ChainConflict, match="a stage job is already queued for this project"):
            m.start("film", "cottage")
        assert m.get("film", "cottage") is None and len(runner.submitted) == 1
    # a single-item reroll, another project's stage job, or a finished one do not block it
    runner.submitted = [
        Job(id="j1", kind="film.keyframe", project=FILM, target={"shot": "s01_sh01"}, label="x", argv=[],
            state="running", created=1.0),
        Job(id="j2", kind="film.direct_videos", project={"kind": "film", "name": "other"}, target={}, label="x",
            argv=[], state="queued", created=1.0),
        Job(id="j3", kind="film.direct_videos", project=FILM, target={}, label="x", argv=[], state="done",
            created=1.0),
    ]
    assert m.start("film", "cottage").state == "running"


def test_finished_when_all_done(film):
    m, runner = manager(film, Steps(DONE))
    chain = m.start("film", "cottage")
    assert chain.state == "finished" and runner.submitted == []

    steps = Steps(ready("acs film export", stage="export"))
    m, runner = manager(film, steps)
    m.start("film", "cottage")
    steps.now = DONE
    m.on_job_change(ended(runner.submitted[0]))
    assert m.get("film", "cottage").state == "finished" and len(runner.submitted) == 1


def test_no_mapped_job_is_stuck(film):
    blocked = ChainStep(stage="breakdown", label="Breakdown", command=None, why="no script.md", needs_you=False)
    m, runner = manager(film, Steps(blocked))
    chain = m.start("film", "cottage")
    assert chain.state == "stuck" and chain.reason == "no script.md" and runner.submitted == []
    m, runner = manager(film, Steps(ready("filmkit dance")))
    assert m.start("film", "cottage").state == "stuck" and runner.submitted == []


def test_chain_stops_when_the_same_command_comes_back(film):
    steps = Steps(ready("acs film direct keyframes"))
    m, runner = manager(film, steps)
    m.start("film", "cottage")
    m.on_job_change(ended(runner.submitted[0]))
    chain = m.get("film", "cottage")
    assert chain.state == "stuck" and chain.reason == (
        "acs film direct keyframes ran and Keyframes still has work (go on); check its log, or run it again")
    assert len(runner.submitted) == 1


def sound_step(why, command="acs story sound"):
    return ChainStep(stage="sound", label="Sound", command=command, why=why, needs_you=False)


@pytest.fixture
def story(studio_root):
    make_story(studio_root / "stories" / "fall")
    make_story(studio_root / "stories" / "rise")
    return studio_root


def test_same_command_with_a_changed_why_is_progress(story):
    # `acs story sound` first only drafts sound.yaml; the stage then still needs `acs story sound`, with new detail
    steps = Steps(sound_step("no sound.yaml yet"))
    m, runner = manager(story, steps)
    chain = m.start("story", "fall")
    assert chain.last_why == "no sound.yaml yet"
    steps.now = sound_step("0 of 4 cues have sound")
    m.on_job_change(ended(runner.submitted[0]))
    chain = m.get("story", "fall")
    assert chain.state == "running" and [j.kind for j in runner.submitted] == ["story.sound_all", "story.sound_all"]
    assert chain.job_id == runner.submitted[1].id and chain.last_why == "0 of 4 cues have sound"
    assert stored(story)[0]["last_why"] == "0 of 4 cues have sound"
    # the same command with the same why again: stuck
    m.on_job_change(ended(runner.submitted[1]))
    chain = m.get("story", "fall")
    assert chain.state == "stuck" and len(runner.submitted) == 2
    assert chain.reason == ("acs story sound ran and Sound still has work (0 of 4 cues have sound); "
                            "check its log, or run it again")


def test_same_command_is_queued_at_most_three_times_in_a_row(story):
    steps = Steps(sound_step("why 1"))
    m, runner = manager(story, steps)
    m.start("story", "fall")
    for n in (2, 3, 4):
        steps.now = sound_step(f"why {n}")
        m.on_job_change(ended(runner.submitted[-1]))
    chain = m.get("story", "fall")
    assert len(runner.submitted) == 3 and chain.state == "stuck" and chain.job_id is None
    assert chain.reason == ("acs story sound ran 3 times in a row and Sound still has work (why 4); "
                            "check its log, or run it again")
    # a different command in between resets the count
    steps.now = sound_step("a")
    m.start("story", "rise")
    for cmd, why in (("acs story music", "b"), ("acs story sound", "c"), ("acs story sound", "d"),
                     ("acs story sound", "e")):
        steps.now = sound_step(why, command=cmd)
        m.on_job_change(ended(runner.submitted[-1]))
    assert len(runner.submitted) == 3 + 5 and m.get("story", "rise").state == "running"


def test_old_chains_json_without_last_why_loads(film):
    (film / ".studio").mkdir()
    old = {"project": FILM, "state": "stuck", "started": 1.0, "step": "Sound", "job_id": None,
           "last_command": "acs story sound", "reason": "stuck", "history": [], "stop_requested": False}
    (film / ".studio" / "chains.json").write_text(json.dumps([old]))
    m, _ = manager(film, Steps(DONE))
    chain = m.get("film", "cottage")
    assert chain is not None and chain.state == "stuck" and chain.last_why is None


def test_running_chain_is_stopped_at_startup(film):
    (film / ".studio").mkdir()
    running = Chain(project=FILM, state="running", started=1.0, step="Keyframes", job_id="jold",
                    last_command="acs film direct keyframes",
                    history=[{"command": "acs film direct keyframes", "job_id": "jold", "state": "queued"}])
    waiting = Chain(project={"kind": "story", "name": "fall"}, state="waiting", started=2.0, reason="pick")
    (film / ".studio" / "chains.json").write_text(json.dumps([running.model_dump(), waiting.model_dump()]))
    steps = Steps(ready("acs film direct videos"))
    m, runner = manager(film, steps)
    m.mark_stale()
    chain = m.get("film", "cottage")
    assert chain.state == "stopped" and chain.reason == "studio restarted"
    assert m.get("story", "fall").state == "waiting"
    assert runner.submitted == [] and steps.calls == []
    m.on_job_change(Job(id="jold", kind="film.direct_keyframes", project=FILM, target={}, label="x", argv=[],
                        state="done", created=1.0))
    assert runner.submitted == [] and m.get("film", "cottage").state == "stopped"   # never resumes
    assert {c["state"] for c in stored(film)} == {"stopped", "waiting"}


def test_mark_stale_without_chains_writes_nothing(film):
    m, _ = manager(film, Steps(DONE))
    m.mark_stale()
    assert not (film / ".studio").exists()


def test_only_one_chain_per_project_in_the_manager(film):
    m, runner = manager(film, Steps(ready("acs film direct keyframes")))
    m.start("film", "cottage")
    with pytest.raises(ChainConflict, match="a chain is already running"):
        m.start("film", "cottage")
    assert len(runner.submitted) == 1


def test_chain_events_published(film):
    published = []
    steps = Steps(ready("acs film direct keyframes"))
    m, runner = manager(film, steps, published)
    m.start("film", "cottage")
    runner.submitted[0] = runner.submitted[0].model_copy(update={"state": "running"})
    m.stop("film", "cottage")
    m.on_job_change(ended(runner.submitted[0]))
    assert [e for e, _ in published] == ["chain_updated"] * 3
    assert [d["state"] for _, d in published] == ["running", "running", "stopped"]
    last = published[-1][1]
    assert last["project"] == FILM and {"step", "reason", "history"} <= set(last)
    assert last == m.get("film", "cottage").model_dump()


def test_chain_never_submits_approve_jobs(film):
    for stage in ("keyframes", "videos", "dialogue", "sheets", "voices"):
        steps = Steps(ready("acs film direct keyframes"))
        m, runner = manager(film, steps)
        m.start("film", "cottage")
        steps.now = needs(stage=stage)
        m.on_job_change(ended(runner.submitted[0]))
        assert m.get("film", "cottage").state == "waiting"
        assert not any("approve" in j.kind for j in runner.submitted)


def test_exception_in_next_step_fails_the_chain(film):
    steps = Steps(ready("acs film direct keyframes"))
    m, runner = manager(film, steps)
    m.start("film", "cottage")
    steps.now = RuntimeError("shots.yaml is broken")
    m.on_job_change(ended(runner.submitted[0]))         # never raises into the runner
    chain = m.get("film", "cottage")
    assert chain.state == "failed" and "shots.yaml is broken" in chain.reason


def test_real_next_step_lookup(studio_root):
    fresh_film(studio_root / "films" / "new")
    runner = FakeRunner()
    m = ChainManager(studio_root, runner, lambda e, d: None)
    chain = m.start("film", "new")
    assert chain.state == "running" and chain.step == "Breakdown" and chain.last_command == "acs film breakdown"
    assert runner.submitted[0].kind == "film.breakdown"
    assert runner.submitted[0].options == {"mode": "auto", "pace": "normal"}
    keyframe_review_film(studio_root / "films" / "cottage")
    chain = m.start("film", "cottage")
    assert chain.state == "waiting" and chain.step == "Keyframes" and len(runner.submitted) == 1


def test_chain_drives_a_real_runner(film):
    """Submitting the next job from inside the runner's on_change must not deadlock."""
    runner = JobRunner(film)
    orig = runner.submit
    runner.submit = lambda j: orig(j.model_copy(update={"argv": [sys.executable, "-c", "pass"]}))
    answers = [ready("acs film direct keyframes"), ready("acs film direct videos", stage="videos"), DONE]
    m = ChainManager(film, runner, lambda e, d: None, next_for=lambda k, n: answers.pop(0))
    runner.on_change = m.on_job_change
    runner.start()
    try:
        m.start("film", "cottage")
        end = time.monotonic() + 10
        while m.get("film", "cottage").state == "running" and time.monotonic() < end:
            time.sleep(0.02)
        chain = m.get("film", "cottage")
        assert chain.state == "finished"
        assert [h["state"] for h in chain.history] == ["done", "done"]
        assert [j.kind for j in runner.jobs()] == ["film.direct_videos", "film.direct_keyframes"]
    finally:
        runner.stop()


# --- the API -----------------------------------------------------------------------------------------------------

@pytest.fixture
def api(film, make_client):
    runner = FakeRunner()
    c = make_client(runner=runner)
    steps = Steps(ready("acs film direct keyframes"))
    c.app.state.chains.next_for = steps
    return c, runner, steps


def test_only_one_chain_per_project(api):
    c, runner, _ = api
    assert c.post("/api/films/cottage/chain").status_code == 201
    r = c.post("/api/films/cottage/chain")
    assert r.status_code == 409 and r.json()["error"] == "a chain is already running"
    assert len(runner.submitted) == 1


def test_chain_start_refused_while_a_stage_job_is_queued(api):
    c, runner, _ = api
    body = {"project": FILM, "target": {}}
    assert c.post("/api/jobs", json={**body, "job": "film.direct_videos"}).status_code == 201
    r = c.post("/api/films/cottage/chain")
    assert r.status_code == 409 and r.json()["error"] == "a stage job is already queued for this project"
    assert [j.kind for j in runner.submitted] == ["film.direct_videos"]
    assert c.get("/api/films/cottage/chain").json() is None


def test_stage_job_refused_while_chain_runs(api):
    c, runner, _ = api
    body = {"project": FILM, "target": {}}
    assert c.post("/api/films/cottage/chain").status_code == 201
    for kind in ("film.direct_keyframes", "film.approve_recommended", "film.sheets_approve_recommended",
                 "film.breakdown"):
        r = c.post("/api/jobs", json={**body, "job": kind})
        assert r.status_code == 409, kind
        assert r.json() == {"error": "stop the chain first", "can_force": False}
    r = c.post("/api/jobs", json={**body, "job": "film.keyframe", "target": {"shot": "s01_sh01"}})
    assert r.status_code == 201
    assert [j.kind for j in runner.submitted] == ["film.direct_keyframes", "film.keyframe"]
    # once the chain ends, stage jobs are accepted again
    c.app.state.chains.on_job_change(ended(runner.submitted[0], "failed", error="x"))
    assert c.post("/api/jobs", json={**body, "job": "film.direct_keyframes"}).status_code == 201


def test_story_auto_refused_while_chain_runs(studio_root, make_client):
    make_story(studio_root / "stories" / "fall")
    runner = FakeRunner()
    c = make_client(runner=runner)
    c.app.state.chains.next_for = Steps(ready("acs story images", stage="images"))
    assert c.post("/api/stories/fall/chain").status_code == 201
    body = {"project": {"kind": "story", "name": "fall"}, "target": {}}
    for kind in ("story.auto", "story.images", "story.board"):
        assert c.post("/api/jobs", json={**body, "job": kind}).status_code == 409, kind
    r = c.post("/api/jobs", json={**body, "job": "story.image", "target": {"beat": "b001"}})
    assert r.status_code == 201


def test_chain_routes(api, studio_root):
    c, runner, steps = api
    assert c.get("/api/films/cottage/chain").json() is None
    assert c.delete("/api/films/cottage/chain").status_code == 404
    r = c.post("/api/films/cottage/chain")
    assert r.status_code == 201
    chain = r.json()
    assert chain["state"] == "running" and chain["project"] == FILM and chain["job_id"] == runner.submitted[0].id
    assert c.get("/api/films/cottage/chain").json() == chain
    stopped = c.delete("/api/films/cottage/chain")
    assert stopped.status_code == 200 and stopped.json()["stop_requested"] is True
    assert c.post("/api/films/nope/chain").status_code == 404
    assert c.get("/api/films/nope/chain").status_code == 404
    assert c.get("/api/stories/nope/chain").status_code == 404
    make_story(studio_root / "stories" / "fall")
    assert c.get("/api/stories/fall/chain").json() is None
    assert c.delete("/api/stories/fall/chain").status_code == 404


def test_runner_changes_drive_the_chain(api):
    c, runner, steps = api
    c.post("/api/films/cottage/chain")
    steps.now = ready("acs film direct videos", stage="videos")
    runner.on_change(ended(runner.submitted[0]))        # what the runner calls when the job ends
    assert [j.kind for j in runner.submitted] == ["film.direct_keyframes", "film.direct_videos"]
    assert c.get("/api/films/cottage/chain").json()["job_id"] == runner.submitted[1].id


def test_stages_view_shows_the_chain(api):
    c, runner, _ = api
    assert c.get("/api/films/cottage/stages").json()["chain"] is None
    c.post("/api/films/cottage/chain")
    v = c.get("/api/films/cottage/stages").json()
    assert v["chain"]["state"] == "running" and v["chain"]["job_id"] == runner.submitted[0].id


def test_app_marks_stale_chains_at_startup(film, make_client):
    (film / ".studio").mkdir()
    running = Chain(project=FILM, state="running", started=1.0, job_id="jold")
    (film / ".studio" / "chains.json").write_text(json.dumps([running.model_dump()]))
    runner = FakeRunner()
    with make_client(runner=runner) as c:
        chain = c.get("/api/films/cottage/chain").json()
        assert chain["state"] == "stopped" and chain["reason"] == "studio restarted"
    assert runner.submitted == []


# --- shutdown and restart ----------------------------------------------------------------------------------------

def test_close_stops_running_chains_and_their_queued_job(film):
    published = []
    steps = Steps(ready("acs film direct keyframes"))
    m, runner = manager(film, steps, published)
    m.start("film", "cottage")
    m.close()
    chain = m.get("film", "cottage")
    assert chain.state == "stopped" and chain.reason == "studio restarted"
    assert runner.submitted[0].state == "cancelled"
    assert published[-1][1]["state"] == "stopped" and stored(film)[0]["state"] == "stopped"
    # a job end reported after close (the runner stopping it, or a late exit 0) is ignored
    steps.now = ready("acs film direct videos", stage="videos")
    m.on_job_change(ended(runner.submitted[0]))
    m.on_job_change(ended(runner.submitted[0], "failed", error="studio stopped"))
    assert len(runner.submitted) == 1 and m.get("film", "cottage").state == "stopped"


def _sleepy(runner):
    orig = runner.submit
    runner.submit = lambda j: orig(j.model_copy(update={"argv": [sys.executable, "-c",
                                                                  "import time; time.sleep(30)"]}))


def _until(fn, timeout=10.0):
    end = time.monotonic() + timeout
    while not fn():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.02)


def test_shutdown_stops_the_chain_instead_of_failing_it(film, make_client):
    runner = JobRunner(film)
    _sleepy(runner)
    with make_client(runner=runner) as c:
        c.app.state.chains.next_for = Steps(ready("acs film direct keyframes"))
        job_id = c.post("/api/films/cottage/chain").json()["job_id"]
        _until(lambda: runner.get(job_id).state == "running")
    assert runner.get(job_id).state == "failed"                      # the runner stopped it
    chain = c.app.state.chains.get("film", "cottage")
    assert chain.state == "stopped" and chain.reason == "studio restarted"
    assert [j.id for j in runner.jobs()] == [job_id]                 # nothing queued after it


def test_shutdown_cancels_the_chains_queued_job(film, make_client):
    runner = JobRunner(film)
    _sleepy(runner)
    with make_client(runner=runner) as c:
        blocker = c.post("/api/jobs", json={"project": FILM, "job": "film.keyframe",
                                            "target": {"shot": "s01_sh01"}}).json()   # a reroll: no stage job
        _until(lambda: runner.get(blocker["id"]).state == "running")
        c.app.state.chains.next_for = Steps(ready("acs film direct keyframes"))
        job_id = c.post("/api/films/cottage/chain").json()["job_id"]
        assert runner.get(job_id).state == "queued"
    assert runner.get(job_id).state == "cancelled"
    assert c.app.state.chains.get("film", "cottage").state == "stopped"


def test_restart_cancels_a_chain_job_left_queued(film, make_client):
    before = JobRunner(film)                       # never started: its job stays queued in the persisted index
    queued = before.submit(Job(id="jleft", kind="film.direct_keyframes", project=FILM, target={}, label="x",
                               argv=[sys.executable, "-c", "pass"], created=time.time()))
    assert queued.state == "queued"
    (film / ".studio" / "chains.json").write_text(json.dumps([Chain(
        project=FILM, state="running", started=1.0, job_id="jleft", last_command="acs film direct keyframes",
        history=[{"command": "acs film direct keyframes", "job_id": "jleft", "state": "queued"}]).model_dump()]))
    runner = JobRunner(film)
    with make_client(runner=runner) as c:
        steps = Steps(ready("acs film direct videos", stage="videos"))
        c.app.state.chains.next_for = steps
        assert runner.get("jleft").state == "cancelled"
        chain = c.get("/api/films/cottage/chain").json()
        assert chain["state"] == "stopped" and chain["reason"] == "studio restarted"
        assert [j.id for j in runner.jobs()] == ["jleft"] and steps.calls == []
    assert JobRunner(film).get("jleft").state == "cancelled"        # persisted, so it never runs later
