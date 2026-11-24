"""End-to-end smoke for slice 4 under the fakes: create a story through the API and run it with the chain; run the
doctor with stub tools; queue a fake model download and see the doctor row turn ok."""
import os
import stat
import sys
import time

import pytest
from fastapi.testclient import TestClient

from filmkit import doctor
from studio.app import create_app
from studio.jobs import JobRunner

from .conftest import KEY


def wait(fn, what, timeout=180):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        v = fn()
        if v:
            return v
        time.sleep(0.2)
    raise AssertionError(f"timed out waiting for {what}")


def stub(bin_dir, name, out="ok"):
    p = bin_dir / name
    p.write_text(f"#!/bin/sh\necho '{out}'\n")
    p.chmod(p.stat().st_mode | stat.S_IEXEC)


@pytest.fixture
def offline(monkeypatch):
    monkeypatch.setattr(doctor, "MACHINE_COMFY_URL", "http://127.0.0.1:9")
    monkeypatch.setattr(doctor, "MACHINE_AUDIO", doctor.AudioConfig(url="http://127.0.0.1:9"))


def test_create_a_story_and_run_it_on_the_fakes(studio_root, monkeypatch):
    for k in ("FILMKIT_FAKE", "FILMKIT_FAKE_BRAIN", "FILMKIT_FAKE_VOICE"):
        monkeypatch.setenv(k, "1")
    app = create_app(studio_root, KEY, port=8787, runner=JobRunner(studio_root))
    with TestClient(app, base_url="http://127.0.0.1:8787") as c:
        c.cookies.set("studio_key_8787", KEY)
        r = c.post("/api/projects", json={"kind": "story", "title": "Smoke", "name": "smoke",
                                          "topic": "a lighthouse keeper", "minutes": 0.3, "aspect": "9:16"})
        assert r.status_code == 201
        assert c.post("/api/stories/smoke/chain").status_code == 201
        chain = wait(lambda: (ch := c.get("/api/stories/smoke/chain").json()) and ch.get("state") != "running" and ch,
                     "the chain to stop")
        jobs = [j for j in c.get("/api/jobs").json() if j["project"] == {"kind": "story", "name": "smoke"}]
        failed = [j for j in jobs if j["state"] == "failed"]
        assert not failed, [(j["label"], j["error"]) for j in failed]
        stages = {s["id"]: s["state"] for s in c.get("/api/stories/smoke/stages").json()["stages"]}
        assert stages["write"] == "done" and stages["board"] == "done", (chain, stages)


def test_doctor_with_stub_tools_and_a_fake_download(studio_root, tmp_path, monkeypatch, offline):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name in ("ffmpeg", "ffprobe", "claude"):
        stub(bin_dir, name, f"{name} 1.0")
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.path.dirname(sys.executable)}")
    monkeypatch.setenv("FILMKIT_FAKE_SETUP", "1")
    models = tmp_path / "models"
    models.mkdir()
    app = create_app(studio_root, KEY, port=8787)
    with TestClient(app, base_url="http://127.0.0.1:8787") as c:
        c.cookies.set("studio_key_8787", KEY)
        checks = {x["id"]: x for x in c.get("/api/doctor").json()["checks"]}
        assert checks["ffmpeg"]["status"] == "ok" and checks["claude"]["status"] == "ok"
        assert checks["comfyui"]["status"] == "missing"
        assert c.put("/api/settings", json={"models_dir": str(models)}).status_code == 200
        row = next(x for x in c.get("/api/doctor").json()["checks"] if x["id"] == "models:ace_step_15_turbo")
        assert row["status"] == "missing" and row["action"] == "models"
        job = c.post("/api/setup/models", json={"templates": row["action_args"]["templates"]}).json()
        wait(lambda: any(j["id"] == job["id"] and j["state"] == "done" for j in c.get("/api/jobs").json()),
             "the download job")
        row = next(x for x in c.get("/api/doctor").json()["checks"] if x["id"] == "models:ace_step_15_turbo")
        assert row["status"] == "ok"
