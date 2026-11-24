import json
import sys
import time
import uuid

import pytest
import yaml
from storykit.models import CastEntry

from studio.jobs import JOB_TABLE, BadJob, Job, JobRunner, build_job

from .helpers import snapshot
from .test_views_sound import FILM_PLAN, make_film, make_story


def job(code, name="x", kind="film.preview", target=None, project=None):
    return Job(id="j" + uuid.uuid4().hex[:12], kind=kind, project=project or {"kind": "film", "name": name},
               target=target or {}, label=name, argv=[sys.executable, "-c", code], created=time.time())


def wait_for(fn, timeout=8.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        v = fn()
        if v:
            return v
        time.sleep(0.02)
    raise AssertionError("timed out")


def finished(runner, j):
    return wait_for(lambda: (g := runner.get(j.id)).state not in ("queued", "running") and g)


@pytest.fixture
def runner(tmp_path):
    r = JobRunner(tmp_path)
    r.start()
    yield r
    r.stop()


# --- argv and validation ---------------------------------------------------------------------------------------

def projects(root):
    make_film(root / "films" / "cottage")
    story = make_story(root / "stories" / "fall")
    story.write_cast_if_absent("tom", CastEntry(kind="character", name="Old Tom", description="a sailor"))
    return root / "films" / "cottage", root / "stories" / "fall"


def test_argv_table(studio_root):
    film, story = projects(studio_root)

    def argv(kind, target, options=None):
        pk, name, path = ("film", "cottage", film) if kind.startswith("film") else ("story", "fall", story)
        j = build_job(studio_root, kind, pk, name, target, options)
        assert j.argv[:4] == [sys.executable, "-m", "acs", JOB_TABLE[kind].tool] and j.argv[-2:] == ["-p", str(path)]
        assert j.state == "queued" and j.id.startswith("j") and len(j.id) == 13
        return j.argv[4:-2]

    assert argv("film.keyframe", {"shot": "s01_sh02"}) == ["keyframes", "s01_sh02", "--takes", "1"]
    assert argv("film.video", {"shot": "s01_sh02"}) == ["videos", "s01_sh02", "--takes", "1"]
    assert argv("film.review_keyframe", {"shot": "s01_sh01"}) == ["review", "s01_sh01", "--kind", "keyframe"]
    assert argv("film.review_video", {"shot": "s01_sh01"}) == ["review", "s01_sh01", "--kind", "video"]
    assert argv("film.dialogue", {"shot": "s01_sh01"}) == ["dialogue", "s01_sh01"]
    assert argv("film.sheets", {"token": "mira"}) == ["sheets", "draw", "mira"]
    assert argv("film.sheets", {"token": "location:lighthouse"}) == ["sheets", "draw", "location:lighthouse"]
    assert argv("film.audition", {"cid": "tom"}) == ["voices", "audition", "tom"]
    assert argv("film.draft_voice", {"cid": "tom"}) == ["voices", "draft", "tom"]
    assert argv("film.sound", {"cue": "e01"}) == ["sound", "reroll", "e01"]
    assert argv("film.preview", {}) == ["preview"]
    assert argv("story.image", {"beat": "b002"}) == ["reroll", "b002", "--image"]
    assert argv("story.line", {"beat": "b002", "line": 1}) == ["reroll", "b002", "--line", "1"]
    assert argv("story.music", {"cue": "c01"}) == ["reroll", "c01", "--music"]
    assert argv("story.sound", {"cue": "e01"}) == ["reroll", "e01", "--sound"]
    assert argv("story.sheets", {"cid": "tom"}) == ["cast", "tom", "--no-voices"]
    assert argv("story.audition", {"cid": "tom"}) == ["cast", "tom", "--no-sheets"]
    assert argv("story.render_preview", {}) == ["render", "--preview"]
    assert argv("story.render", {}) == ["render"]
    assert build_job(studio_root, "film.video", "film", "cottage", {"shot": "s01_sh02"}).label == (
        "New video for s01_sh02")
    assert argv("film.breakdown", {}) == ["breakdown", "--mode", "auto", "--pace", "normal"]
    assert argv("film.sheets_draw", {}) == ["sheets", "draw"]
    assert argv("film.voices_draft", {}) == ["voices", "draft", "--pending"]
    assert argv("film.voices_audition", {}) == ["voices", "audition", "--pending"]
    assert argv("film.dialogue_all", {}) == ["dialogue"]
    assert argv("film.direct_keyframes", {}) == ["direct", "keyframes"]
    assert argv("film.direct_videos", {}) == ["direct", "videos"]
    assert argv("film.approve_recommended", {}) == ["approve", "--recommended"]
    assert argv("film.sheets_approve_recommended", {}) == ["sheets", "approve", "--recommended"]
    assert argv("film.sound_plan", {}) == ["sound", "plan"]
    assert argv("film.sound_make", {}) == ["sound", "make"]
    assert argv("film.export", {}) == ["export"]
    assert argv("story.write", {}) == ["write"]
    assert argv("story.board", {}) == ["board"]
    assert argv("story.cast_all", {}) == ["cast"]
    assert argv("story.voice", {}) == ["voice"]
    assert argv("story.revoice", {}) == ["revoice"]
    assert argv("story.music_all", {}) == ["music"]
    assert argv("story.sound_all", {}) == ["sound"]
    assert argv("story.images", {}) == ["images"]
    assert argv("story.export", {}) == ["export"]
    j = build_job(studio_root, "story.auto", "story", "fall", {})
    assert j.argv == [sys.executable, "-m", "acs", "story", "auto", str(story)]
    assert j.label == "Auto (decides picks itself)"
    assert build_job(studio_root, "film.breakdown", "film", "cottage", {}).options == {
        "mode": "auto", "pace": "normal"}


def test_breakdown_options(studio_root):
    film, _ = projects(studio_root)
    j = build_job(studio_root, "film.breakdown", "film", "cottage", {}, {"mode": "scenes", "pace": "dense"})
    assert j.argv[4:] == ["breakdown", "--mode", "scenes", "--pace", "dense", "-p", str(film)]
    assert j.options == {"mode": "scenes", "pace": "dense"}
    j = build_job(studio_root, "film.breakdown", "film", "cottage", {}, {"pace": "sparse"})
    assert j.options == {"mode": "auto", "pace": "sparse"}


def test_board_mode_option_argv(studio_root):
    _, story = projects(studio_root)
    j = build_job(studio_root, "story.board", "story", "fall", {}, {"mode": "fresh"})
    assert j.argv[4:] == ["board", "--fresh", "-p", str(story)]
    assert "--fresh" not in build_job(studio_root, "story.board", "story", "fall", {}, {"mode": "keep"}).argv


def _publish_yaml(story, count=3):
    from storykit.project import StoryProject
    from storykit.publish.model import PublishPlan, ThumbPick, save_publish
    picks = [ThumbPick(beat=f"b{i:03d}", hook="The first picture") for i in (2, 4, 6)][:count]
    save_publish(StoryProject.load(story), PublishPlan(title="Tale", thumbnails=picks))


def test_every_job_label_reads_as_a_sentence():
    targets = {"shot": "s01_sh01", "token": "mira", "cid": "mira", "cue": "c01", "beat": "b001", "line": 1, "n": "1",
               "shape": "cover"}
    for kind, spec in JOB_TABLE.items():
        label = spec.label({k: targets[k] for k in spec.target_keys})
        assert label[:1].isupper() and "·" not in label and "reroll" not in label, (kind, label)


def test_publish_jobs_argv_labels_and_targets(studio_root):
    _, story = projects(studio_root)

    def build(kind, target, options=None):
        return build_job(studio_root, kind, "story", "fall", target, options)

    with pytest.raises(BadJob, match="no publish.yaml"):
        build("story.thumbnail_redo", {"n": "1", "shape": "thumbnail"})
    j = build("story.publish", {})                    # the stage job needs no publish.yaml (it drafts one)
    assert j.argv[4:] == ["publish", "-p", str(story)] and j.label == "Publish kit"
    assert j.options == {"redraft": "false"}
    assert build("story.publish", {}, {"redraft": "true"}).argv[4:] == ["publish", "--redraft", "-p", str(story)]
    _publish_yaml(story)
    j = build("story.thumbnail_redo", {"n": "2", "shape": "thumbnail"})
    assert j.argv[4:] == ["publish", "--redo", "2", "-p", str(story)] and j.label == "Redo thumbnail 2 with GPU"
    j = build("story.thumbnail_redo", {"n": "3", "shape": "cover"})
    assert j.argv[4:] == ["publish", "--redo", "3", "--cover", "-p", str(story)]
    assert j.label == "Redo cover 3 with GPU"
    j = build("story.thumbnail_accept", {"n": "1", "shape": "thumbnail"})
    assert j.argv[4:] == ["publish", "--accept", "1", "-p", str(story)] and j.label == "Accept thumbnail 1"
    j = build("story.thumbnail_accept", {"n": "1", "shape": "cover"})
    assert j.argv[4:] == ["publish", "--accept", "1", "--cover", "-p", str(story)] and j.label == "Accept cover 1"
    for kind in ("story.thumbnail_redo", "story.thumbnail_accept"):
        for target in ({"n": "4", "shape": "cover"}, {"n": "0", "shape": "thumbnail"},
                       {"n": "1", "shape": "poster"}, {"n": 1, "shape": "cover"}, {"n": "1"},
                       {"n": "1", "shape": "cover", "beat": "b002"}):
            with pytest.raises(BadJob):
                build(kind, target)
    with pytest.raises(BadJob):
        build("story.publish", {}, {"redraft": "yes"})
    _publish_yaml(story, count=2)                     # fewer pictures, fewer thumbnails
    with pytest.raises(BadJob, match="there are 2 thumbnails"):
        build("story.thumbnail_redo", {"n": "3", "shape": "thumbnail"})


BAD_OPTIONS = [
    ("film.breakdown", "film", "cottage", {"nope": "x"}),
    ("film.breakdown", "film", "cottage", {"mode": "weird"}),
    ("film.breakdown", "film", "cottage", {"mode": 1}),
    ("film.breakdown", "film", "cottage", {"mode": True}),
    ("film.export", "film", "cottage", {"mode": "auto"}),
    ("story.board", "story", "fall", {"mode": "yes"}),
    ("story.board", "story", "fall", {"force": "true"}),
]


def test_bad_options_are_refused(studio_root, client):
    projects(studio_root)
    for kind, pk, name, options in BAD_OPTIONS:
        with pytest.raises(BadJob):
            build_job(studio_root, kind, pk, name, {}, options)
        r = client.post("/api/jobs", json={"project": {"kind": pk, "name": name}, "job": kind, "target": {},
                                           "options": options})
        assert r.status_code == 400 and r.json()["error"], (kind, options)
    assert client.get("/api/jobs").json() == []


BAD = [
    ("film.video", "film", "cottage", {"shot": "s09_sh09"}),
    ("film.video", "film", "cottage", {}),
    ("film.video", "film", "cottage", {"shot": "s01_sh01", "extra": "x"}),
    ("film.video", "film", "cottage", {"shot": "--help"}),
    ("film.sheets", "film", "cottage", {"token": "nobody"}),
    ("film.audition", "film", "cottage", {"cid": "nobody"}),
    ("film.sound", "film", "cottage", {"cue": "zz"}),
    ("film.preview", "film", "cottage", {"shot": "s01_sh01"}),
    ("film.nonsense", "film", "cottage", {}),
    ("story.video", "story", "fall", {}),
    ("film.video", "story", "fall", {"shot": "s01_sh01"}),
    ("story.image", "story", "fall", {"beat": "b999"}),
    ("story.image", "story", "fall", {"beat": "b001"}),
    ("story.line", "story", "fall", {"beat": "b002", "line": 0}),
    ("story.line", "story", "fall", {"beat": "b002", "line": 2}),
    ("story.line", "story", "fall", {"beat": "b002", "line": "1"}),
    ("story.line", "story", "fall", {"beat": "b002", "line": True}),
    ("story.line", "story", "fall", {"beat": "b002"}),
    ("story.music", "story", "fall", {"cue": "e01"}),
    ("story.sound", "story", "fall", {"cue": "zz"}),
    ("story.sheets", "story", "fall", {"cid": "zz"}),
    ("story.audition", "story", "fall", {"cid": "zz"}),
]


def test_job_targets_are_validated_before_queueing(studio_root, client):
    projects(studio_root)
    for kind, pk, name, target in BAD:
        with pytest.raises(BadJob):
            build_job(studio_root, kind, pk, name, target)
        r = client.post("/api/jobs", json={"project": {"kind": pk, "name": name}, "job": kind, "target": target})
        assert r.status_code == 400 and r.json()["error"], (kind, target)
    assert client.get("/api/jobs").json() == []
    assert not (studio_root / ".studio").exists()
    r = client.post("/api/jobs", json={"project": {"kind": "film", "name": "nope"}, "job": "film.preview"})
    assert r.status_code == 404


# --- runner ----------------------------------------------------------------------------------------------------

def test_construction_and_reads_create_nothing(tmp_path):
    before = snapshot(tmp_path)
    r = JobRunner(tmp_path)
    assert r.jobs() == [] and r.running_targets("film", "x") == set()
    assert snapshot(tmp_path) == before


def test_fifo_one_at_a_time(runner):
    a, b = job("import time; print('a'); time.sleep(0.3)"), job("import time; print('b'); time.sleep(0.3)")
    runner.submit(a), runner.submit(b)
    ga, gb = finished(runner, a), finished(runner, b)
    assert ga.state == gb.state == "done" and ga.exit_code == 0
    assert ga.finished <= gb.started
    assert [j.id for j in runner.jobs()] == [b.id, a.id]


def test_failed_job_records_exit_and_error(runner):
    j = job("import sys; print('boom'); sys.exit(3)")
    runner.submit(j)
    g = finished(runner, j)
    assert (g.state, g.exit_code, g.error) == ("failed", 3, "boom")


def test_cancel_running_and_queued(runner):
    long_, queued = job("import time; time.sleep(30)"), job("print('never')")
    runner.submit(long_), runner.submit(queued)
    wait_for(lambda: runner.get(long_.id).state == "running")
    assert runner.cancel(queued.id).state == "cancelled"
    t0 = time.monotonic()
    runner.cancel(long_.id)
    g = finished(runner, long_)
    assert g.state == "cancelled" and time.monotonic() - t0 < 6
    q = runner.get(queued.id)
    assert q.state == "cancelled" and q.started is None and runner.log(queued.id) == ""


def test_cancel_escalates_to_kill(runner):
    j = job("import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); print('up', flush=True); time.sleep(30)")
    runner.submit(j)
    wait_for(lambda: "up" in runner.log(j.id))
    t0 = time.monotonic()
    runner.cancel(j.id)
    assert finished(runner, j).state == "cancelled" and time.monotonic() - t0 < 8


def test_log_and_tail(runner):
    j = job("for i in range(30): print('line', i)")
    runner.submit(j)
    g = finished(runner, j)
    assert runner.log(j.id).splitlines() == [f"line {i}" for i in range(30)]
    assert g.log_tail == [f"line {i}" for i in range(10, 30)]


def test_job_logs_are_plain_text_even_with_force_color(runner, monkeypatch):
    monkeypatch.setenv("FORCE_COLOR", "1")
    monkeypatch.setenv("CLICOLOR_FORCE", "1")
    j = job("import os; print(os.environ.get('FORCE_COLOR'), os.environ.get('CLICOLOR_FORCE'), os.environ['NO_COLOR']);"
            "print('\\x1b[31mred\\x1b[0m')")
    runner.submit(j)
    g = finished(runner, j)
    assert g.log_tail[0] == "None None 1"
    assert g.log_tail[1] == "red"


def test_running_job_at_startup_is_marked_failed(tmp_path):
    stale = job("pass")
    stale.state, stale.started = "running", time.time()
    waiting = job("print('ok')")
    d = tmp_path / ".studio" / "jobs"
    d.mkdir(parents=True)
    (d / "index.json").write_text(json.dumps([waiting.model_dump(), stale.model_dump()]))
    r = JobRunner(tmp_path)
    r.start()
    try:
        r.start()  # idempotent
        g = finished(r, waiting)
        assert g.state == "done"
        s = r.get(stale.id)
        assert (s.state, s.error) == ("failed", "studio restarted") and s.finished
    finally:
        r.stop()


def test_history_survives_restart(tmp_path):
    r = JobRunner(tmp_path)
    r.start()
    j = job("print('hi')")
    r.submit(j)
    finished(r, j)
    r.stop()
    again = JobRunner(tmp_path)
    assert [x.id for x in again.jobs()] == [j.id]
    assert again.get(j.id).state == "done" and again.log(j.id).strip() == "hi"
    assert not list((tmp_path / ".studio" / "jobs").glob("*.tmp"))


def test_history_keeps_last_200(tmp_path):
    r = JobRunner(tmp_path)
    for i in range(205):
        j = job("pass", name=str(i))
        j.state = "done"
        r._jobs.append(j)
    r.submit(job("pass"))
    assert len(r.jobs()) == 200
    assert len(json.loads((tmp_path / ".studio" / "jobs" / "index.json").read_text())) == 200


def test_on_change_is_called(tmp_path):
    seen = []
    r = JobRunner(tmp_path, on_change=lambda j: seen.append(j.state))
    r.start()
    try:
        j = job("print(1)")
        r.submit(j)
        finished(r, j)
        wait_for(lambda: "done" in seen)
    finally:
        r.stop()
    assert seen[0] == "queued" and "running" in seen


def test_running_targets(tmp_path):
    r = JobRunner(tmp_path)
    r.submit(job("pass", kind="film.video", target={"shot": "s01"}, project={"kind": "film", "name": "a"}))
    r.submit(job("pass", kind="story.line", target={"beat": "b002", "line": 1},
                 project={"kind": "story", "name": "a"}))
    r.submit(job("pass", kind="film.sound", target={"cue": "e01"}, project={"kind": "film", "name": "a"}))
    r.submit(job("pass", kind="film.preview", project={"kind": "film", "name": "a"}))
    done = job("pass", kind="film.video", target={"shot": "s09"}, project={"kind": "film", "name": "a"})
    r.submit(done)
    r.cancel(done.id)
    assert r.running_targets("film", "a") == {"s01", "e01"}
    assert r.running_targets("story", "a") == {"b002"}
    assert r.running_targets("film", "b") == set()



def test_busy(tmp_path):
    r = JobRunner(tmp_path)
    assert r.busy("story", "a") is False
    r.submit(job("pass", kind="story.board", project={"kind": "story", "name": "a"}))
    done = job("pass", kind="story.write", project={"kind": "story", "name": "b"})
    r.submit(done)
    r.cancel(done.id)
    assert r.busy("story", "a") is True
    assert r.busy("story", "b") is False and r.busy("film", "a") is False

# --- API -------------------------------------------------------------------------------------------------------

def test_jobs_api(studio_root, make_client):
    projects(studio_root)
    runner = JobRunner(studio_root)
    runner.start()
    try:
        c = make_client(runner=runner)
        body = {"project": {"kind": "film", "name": "cottage"}, "job": "film.preview", "target": {}}
        # the runner executes fixed argv; swap the python so no real CLI runs
        orig = runner.submit
        runner.submit = lambda j: orig(j.model_copy(update={"argv": [sys.executable, "-c", "print('hello')"]}))
        r = c.post("/api/jobs", json=body)
        assert r.status_code == 201
        j = r.json()
        assert j["kind"] == "film.preview" and j["project"] == {"kind": "film", "name": "cottage"}
        wait_for(lambda: c.get("/api/jobs").json()[0]["state"] == "done")
        listed = c.get("/api/jobs").json()
        assert [x["id"] for x in listed] == [j["id"]]
        log = c.get(f"/api/jobs/{j['id']}/log")
        assert log.headers["content-type"].startswith("text/plain") and log.text.strip() == "hello"
        assert c.delete(f"/api/jobs/{j['id']}").json()["state"] == "done"
        assert c.get("/api/jobs/jnope/log").status_code == 404
        assert c.delete("/api/jobs/jnope").status_code == 404
        assert c.post("/api/jobs", json={**body, "bogus": 1}).status_code == 422
    finally:
        runner.stop()


def test_app_starts_and_stops_its_runner(studio_root):
    from fastapi.testclient import TestClient
    from studio.app import create_app
    app = create_app(studio_root, "k" * 64)
    assert isinstance(app.state.runner, JobRunner) and app.state.runner._thread is None
    with TestClient(app, base_url="http://127.0.0.1:8787"):
        assert app.state.runner._thread.is_alive()
    assert app.state.runner._thread is None


# --- the worker survives surprises ---------------------------------------------------------------------------------

def test_worker_survives_unexpected_errors(runner, monkeypatch):
    import subprocess
    real = subprocess.Popen
    calls = []

    def flaky(argv, **kw):
        calls.append(argv)
        if len(calls) == 1:
            raise ValueError("bad popen")
        return real(argv, **kw)

    monkeypatch.setattr(subprocess, "Popen", flaky)
    a, b = job("print('a')"), job("print('b')")
    runner.submit(a), runner.submit(b)
    ga, gb = finished(runner, a), finished(runner, b)
    assert ga.state == "failed" and "bad popen" in ga.error and ga.finished
    assert gb.state == "done"
    assert runner._current is None and runner._proc is None


def test_persist_failure_in_finish_fails_the_job_and_continues(runner, monkeypatch):
    real = runner._persist
    boom = {"on": True}

    def persist():
        if boom["on"] and any(j.state in ("done", "failed") and j.error is None for j in runner._jobs):
            boom["on"] = False
            raise OSError("disk full")
        real()

    monkeypatch.setattr(runner, "_persist", persist)
    a, b = job("print('a')"), job("print('b')")
    runner.submit(a), runner.submit(b)
    ga, gb = finished(runner, a), finished(runner, b)
    assert ga.state == "failed" and "disk full" in ga.error
    assert gb.state == "done" and runner._current is None


def test_exit_zero_wins_over_a_late_cancel(runner):
    j = job("print('x')")
    runner.submit(j)
    wait_for(lambda: runner.get(j.id).state in ("running", "done"))
    finished(runner, j)
    # simulate the race directly: a cancel flagged just as the process ended cleanly
    k = job("pass")
    k.state = "running"
    runner._jobs.append(k)
    runner._cancelling = True

    class Done:
        returncode = 0

    runner._finish(k, Done(), None, [])
    assert k.state == "done"


def test_stop_keeps_thread_if_join_did_not_finish(tmp_path):
    r = JobRunner(tmp_path)
    r.start()
    t = r._thread
    r._thread = type("T", (), {"is_alive": lambda s: True, "join": lambda s, timeout=None: None})()
    r.stop()
    assert r._thread is not None
    r._thread = t
    r.stop()
    assert r._thread is None


def test_running_transition_persist_failure_fails_the_job_and_continues(runner, monkeypatch):
    real = runner._persist
    state = {"first": True}

    def persist():
        if state["first"] and any(j.state == "running" for j in runner._jobs):
            state["first"] = False
            raise OSError("disk full")
        real()

    monkeypatch.setattr(runner, "_persist", persist)
    a, b = job("print('a')"), job("print('b')")
    runner.submit(a), runner.submit(b)
    ga, gb = finished(runner, a), finished(runner, b)
    assert ga.state == "failed" and "disk full" in ga.error
    assert gb.state == "done" and runner._current is None


def test_jobs_dir_and_projectless_jobs(tmp_path):
    r = JobRunner(tmp_path, jobs_dir=".studio/setup-jobs")
    r.start()
    try:
        j = Job(id="j" + uuid.uuid4().hex[:12], kind="setup.ffmpeg", project=None, target={}, label="install ffmpeg",
                argv=[sys.executable, "-c", "import os; print(os.getcwd())"], created=time.time())
        r.submit(j)
        done = finished(r, j)
        assert done.state == "done" and done.log_tail[-1].endswith(str(tmp_path.name))     # cwd = root
        assert (tmp_path / ".studio" / "setup-jobs" / "index.json").is_file()
        assert not (tmp_path / ".studio" / "jobs").exists()
        assert r.running_targets("film", "x") == set()
    finally:
        r.stop()
