import asyncio
import json
import socket
import threading
import time

import httpx
import pytest
import uvicorn

from studio import events
from studio.app import create_app
from studio.events import EventHub
from studio.jobs import Job, JobRunner
from studio.watch import Debouncer, ProjectWatcher, classify

from .test_jobs import finished, job, wait_for

KEY = "k" * 64


# --- hub ---------------------------------------------------------------------------------------------------------

def test_hub_fans_out_to_every_subscriber_from_another_thread():
    async def main():
        hub = EventHub()
        hub.bind(asyncio.get_running_loop())
        a, b = hub.subscribe(), hub.subscribe()
        threading.Thread(target=hub.publish, args=("job_updated", {"id": "j1"})).start()
        assert await asyncio.wait_for(a.get(), 2) == ("job_updated", {"id": "j1"})
        assert await asyncio.wait_for(b.get(), 2) == ("job_updated", {"id": "j1"})
        hub.unsubscribe(a)
        hub.publish("ping", {})
        assert await asyncio.wait_for(b.get(), 2) == ("ping", {})
        await asyncio.sleep(0)
        assert a.empty()
    asyncio.run(main())


def test_publish_without_a_loop_is_a_noop():
    EventHub().publish("ping", {})


def test_stalled_subscriber_does_not_block_others():
    async def main():
        hub = EventHub()
        hub.bind(asyncio.get_running_loop())
        slow, fast = hub.subscribe(), hub.subscribe()
        for i in range(events.QUEUE_SIZE + 5):
            hub.publish("job_updated", {"i": i})
            await fast.get()
        assert slow.full()
    asyncio.run(main())


def test_stream_pings_and_unsubscribes(monkeypatch):
    monkeypatch.setattr(events, "PING_INTERVAL_S", 0.05)

    async def main():
        hub = EventHub()
        hub.bind(asyncio.get_running_loop())
        gen = events.stream(hub)
        assert await anext(gen) == ": connected\n\n"
        assert await anext(gen) == "event: ping\ndata: {}\n\n"
        hub.publish("project_changed", {"kind": "film", "name": "a"})
        assert await anext(gen) == 'event: project_changed\ndata: {"kind": "film", "name": "a"}\n\n'
        assert len(hub._subscribers) == 1
        await gen.aclose()
        assert not hub._subscribers
    asyncio.run(main())


# --- SSE route over a real server (TestClient buffers whole responses, so it cannot read a live stream) ---------

class Live:
    def __init__(self, app, port):
        self.app, self.port = app, port
        self.server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
        self.thread = threading.Thread(target=self.server.run, daemon=True)

    def __enter__(self):
        self.thread.start()
        wait_for(lambda: self.server.started)
        return self

    def __exit__(self, *exc):
        self.server.should_exit = True
        self.thread.join(10)
        assert not self.thread.is_alive()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.port}"


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def read_events(lines, n):
    out, ev = [], None
    for line in lines:
        if line.startswith("event: "):
            ev = line[7:]
        elif line.startswith("data: "):
            out.append((ev, json.loads(line[6:])))
            if len(out) == n:
                return out
    return out


def test_events_route_streams_published_events(studio_root, monkeypatch):
    monkeypatch.setattr(events, "PING_INTERVAL_S", 0.1)
    port = free_port()
    app = create_app(studio_root, KEY, port=port)
    with Live(app, port) as live:
        assert httpx.get(f"{live.url}/api/events", timeout=5).status_code == 401
        with httpx.stream("GET", f"{live.url}/api/events?key={KEY}", timeout=5) as r:
            assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
            lines = r.iter_lines()
            wait_for(lambda: app.state.hub._subscribers)
            app.state.hub.publish("project_changed", {"kind": "story", "name": "x"})
            got, end = [], time.monotonic() + 5
            while time.monotonic() < end and not (("project_changed", {"kind": "story", "name": "x"}) in got
                                                  and any(e == "ping" for e, _ in got)):
                got += read_events(lines, 1)
            assert ("project_changed", {"kind": "story", "name": "x"}) in got
            assert any(e == "ping" for e, _ in got)
        wait_for(lambda: not app.state.hub._subscribers)  # the client left


def test_runner_changes_reach_the_stream_and_the_old_callback(studio_root):
    seen = []
    runner = JobRunner(studio_root, on_change=lambda j: seen.append(j.state))
    port = free_port()
    app = create_app(studio_root, KEY, port=port, runner=runner)
    with Live(app, port) as live:
        with httpx.stream("GET", f"{live.url}/api/events?key={KEY}", timeout=10) as r:
            wait_for(lambda: app.state.hub._subscribers)
            j = job("print(1)", name="a")
            runner.submit(j)
            got = read_events(r.iter_lines(), 4)
        names = [e for e, _ in got]
        assert names.count("job_updated") == 3 and "project_changed" in names
        assert ("project_changed", {"kind": "film", "name": "a"}) in got
        assert [d["state"] for e, d in got if e == "job_updated"] == ["queued", "running", "done"]
        wait_for(lambda: "done" in seen)
        assert seen[0] == "queued"


def test_runner_on_change_is_wired_and_safe_before_the_loop_exists(studio_root):
    app = create_app(studio_root, KEY)
    assert isinstance(app.state.hub, EventHub) and app.state.runner.on_change is not None
    app.state.runner.on_change(Job(id="j", kind="film.preview", project={"kind": "film", "name": "a"}, target={},
                                   label="x", argv=[], created=0.0, state="failed"))  # no loop yet: safe no-op


# --- classify and debounce -------------------------------------------------------------------------------------

@pytest.mark.parametrize("rel,expected", [
    ("films/a/takes/x.png", ("film", "a")),
    ("stories/b c/beats/é.json", ("story", "b c")),
    ("films/a/film.yaml", ("film", "a")),
    ("films/a/.studio/jobs/index.json", None),
    ("films/a/brain/log/1.json", None),
    ("films/a/brain/other.json", ("film", "a")),
    ("films/a/takes/x.png.tmp123", None),
    ("films/a/takes/x.part.png", None),
    ("stories/b/story.yaml.lock", None),
    ("stories/b/.story.yaml.lock", None),
    ("stories/b/.DS_Store", None),
    ("films/a", None),
    ("films/loose.txt", None),
    ("other/a/x.png", None),
    ("films/.hidden/x.png", None),
])
def test_classify(tmp_path, rel, expected):
    assert classify(tmp_path, tmp_path / rel) == expected


def test_classify_outside_root(tmp_path):
    assert classify(tmp_path / "root", tmp_path / "elsewhere" / "films" / "a" / "x") is None


def test_debounce_with_fake_clock():
    now = [0.0]
    d = Debouncer(0.5, clock=lambda: now[0])
    d.touch(("film", "a"))
    now[0] = 0.3
    d.touch(("film", "a")), d.touch(("story", "b"))
    now[0] = 0.7
    assert d.due() == []                      # a was touched at 0.3, b at 0.3
    now[0] = 0.8
    assert sorted(d.due()) == [("film", "a"), ("story", "b")]
    assert d.due() == [] and not d.pending()


def test_watcher_note_and_flush_publishes_once(tmp_path):
    published, now = [], [0.0]

    class Hub:
        def publish(self, event, data):
            published.append((event, data))

    w = ProjectWatcher(tmp_path, Hub(), delay=0.5, clock=lambda: now[0])
    w.note([tmp_path / "films/a/x.png", tmp_path / "films/a/y.png", tmp_path / "films/a/.studio/z"])
    w.flush()
    assert published == []
    now[0] = 0.6
    w.flush(), w.flush()
    assert published == [("project_changed", {"kind": "film", "name": "a"})]


def test_watcher_sees_real_file_changes(studio_root, monkeypatch):
    import studio.watch as watch
    monkeypatch.setattr(watch, "POLL_MS", 50)
    (studio_root / "films" / "a").mkdir()

    async def main():
        hub = EventHub()
        hub.bind(asyncio.get_running_loop())
        q = hub.subscribe()
        w = ProjectWatcher(studio_root.resolve(), hub, delay=0.1)
        w.start()
        await asyncio.sleep(0.3)
        (studio_root / "films" / "a" / "x.png").write_bytes(b"1")
        (studio_root / "films" / "a" / "x.png.tmp1").write_bytes(b"1")
        got = await asyncio.wait_for(q.get(), 5)
        await w.stop()
        assert got == ("project_changed", {"kind": "film", "name": "a"})
        assert w._task is None
    asyncio.run(main())


def test_watcher_without_folders_does_nothing(tmp_path):
    async def main():
        w = ProjectWatcher(tmp_path, EventHub())
        w.start()
        assert w._task is None
        await w.stop()
    asyncio.run(main())


def test_open_stream_does_not_block_shutdown_and_runner_stops(studio_root):
    from studio.cli import make_server
    stopped = []
    runner = JobRunner(studio_root)
    real_stop = runner.stop
    runner.stop = lambda: (stopped.append(1), real_stop())
    port = free_port()
    app = create_app(studio_root, KEY, port=port, runner=runner)
    server = make_server(app, port)
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    wait_for(lambda: server.started)
    with httpx.stream("GET", f"http://127.0.0.1:{port}/api/events?key={KEY}", timeout=10) as r:
        wait_for(lambda: app.state.hub._subscribers)
        server.handle_exit(2, None)  # what Ctrl+C does
        t.join(8)
        assert not t.is_alive()
        assert stopped == [1] and runner._thread is None
        list(r.iter_lines())  # the stream was ended cleanly


def test_ensure_watching_picks_up_a_folder_made_later(tmp_path):
    async def main():
        hub = EventHub()
        hub.bind(asyncio.get_running_loop())
        seen = []
        hub.publish = lambda kind, data: seen.append((kind, data))      # capture
        w = ProjectWatcher(tmp_path, hub, delay=0.05)
        w.start()                                    # neither folder exists: nothing watched
        assert w._task is None
        (tmp_path / "stories").mkdir()
        await w.ensure_watching()
        assert w._task is not None
        await asyncio.sleep(0.3)
        (tmp_path / "stories" / "s").mkdir()
        (tmp_path / "stories" / "s" / "story.yaml").write_text("title: S\n")
        for _ in range(60):
            if ("project_changed", {"kind": "story", "name": "s"}) in seen:
                break
            await asyncio.sleep(0.1)
        await w.stop()
        assert ("project_changed", {"kind": "story", "name": "s"}) in seen
    asyncio.run(main())
