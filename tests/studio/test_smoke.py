import time

from fastapi.testclient import TestClient

from studio.app import create_app
from studio.jobs import JobRunner

from ..conftest import build_project
from .conftest import KEY


def test_keyframe_job_then_approve_end_to_end(studio_root, monkeypatch):
    monkeypatch.setenv("FILMKIT_FAKE", "1")
    build_project(studio_root / "films" / "smoke")
    runner = JobRunner(studio_root)
    app = create_app(studio_root, KEY, port=8787, runner=runner)
    shot_url = "/api/films/smoke/shots/s01_sh01"
    try:
        with TestClient(app, base_url="http://127.0.0.1:8787") as c:  # the lifespan starts the runner
            c.cookies.set("studio_key_8787", KEY)
            assert c.get(shot_url).json()["keyframes"] == []

            r = c.post("/api/jobs", json={"project": {"kind": "film", "name": "smoke"},
                                          "job": "film.keyframe", "target": {"shot": "s01_sh01"}})
            assert r.status_code == 201, r.text
            job_id = r.json()["id"]

            end = time.monotonic() + 60
            job = r.json()
            while time.monotonic() < end:
                job = next(j for j in c.get("/api/jobs").json() if j["id"] == job_id)
                if job["state"] not in ("queued", "running"):
                    break
                time.sleep(0.1)
            log = c.get(f"/api/jobs/{job_id}/log").text
            assert job["state"] == "done", f"job {job['state']}: error={job.get('error')!r}\nlog tail:\n{log[-1500:]}"

            takes = c.get(shot_url).json()["keyframes"]
            assert len(takes) == 1 and takes[0]["outcome"] == "ok" and takes[0]["file"]

            r = c.post("/api/films/smoke/approve", json={"kind": "keyframe", "shot": "s01_sh01", "take": takes[0]["id"]})
            assert r.status_code == 200, r.text
            row = next(s for s in c.get("/api/films/smoke").json()["shots"] if s["id"] == "s01_sh01")
            assert row["status"] == "keyframe_approved"
    finally:
        runner.stop()
