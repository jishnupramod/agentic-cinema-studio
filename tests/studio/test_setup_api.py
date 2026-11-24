import sys
import time

import pytest

from filmkit import doctor
from filmkit.scaffold import init_project
from filmkit.settings import load_settings
from studio.jobs import JobRunner

from .conftest import KEY


@pytest.fixture(autouse=True)
def offline(monkeypatch, tmp_path):
    monkeypatch.setattr(doctor, "MACHINE_COMFY_URL", "http://127.0.0.1:9")
    monkeypatch.setattr(doctor, "MACHINE_AUDIO", doctor.AudioConfig(url="http://127.0.0.1:9"))
    monkeypatch.setenv("PATH", str(tmp_path / "nobin"))
    monkeypatch.setenv("FILMKIT_FAKE_SETUP", "1")


def wait(fn, timeout=30):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        v = fn()
        if v:
            return v
        time.sleep(0.1)
    raise AssertionError("timed out")


def test_machine_doctor(client):
    body = client.get("/api/doctor").json()
    ids = [c["id"] for c in body["checks"]]
    assert ids[:4] == ["ffmpeg", "claude", "comfyui", "comfy-nodes"] and "stable-audio" in ids
    assert body["models_dir"] is None
    assert all({"status", "fix", "action", "needed_by", "note"} <= set(c) for c in body["checks"])


def test_doctor_is_cached_until_fresh(client, monkeypatch):
    calls = []
    real = doctor.run_checks
    monkeypatch.setattr("studio.routes_setup.run_checks", lambda *a, **k: calls.append(1) or real(*a, **k))
    client.get("/api/doctor")
    client.get("/api/doctor")
    assert len(calls) == 1
    client.get("/api/doctor?fresh=1")
    assert len(calls) == 2


def test_project_doctor(client, studio_root):
    init_project(studio_root / "films" / "f", "F", blank=True)
    checks = client.get("/api/films/f/doctor").json()["checks"]
    voice = next(c for c in checks if c["id"] == "voicestudio")
    assert voice["needed_by"] == ["voices", "dialogue", "sound"]
    assert client.get("/api/films/nope/doctor").status_code == 404
    assert client.get("/api/stories/nope/doctor").status_code == 404
    (studio_root / "films" / "f" / "film.yaml").write_text("title: [broken\n")
    assert client.get("/api/films/f/doctor?fresh=1").status_code == 409


def test_settings_put(client, tmp_path):
    r = client.put("/api/settings", json={"models_dir": str(tmp_path / "missing")})
    assert r.status_code == 422 and "models_dir" in r.json()["fields"]
    (tmp_path / "file.txt").write_text("x")
    assert client.put("/api/settings", json={"models_dir": str(tmp_path / "file.txt")}).status_code == 422
    assert client.put("/api/settings", json={"models_dir": 5}).status_code == 422
    r = client.put("/api/settings", json={"models_dir": str(tmp_path) + "/"})
    assert r.status_code == 200 and r.json() == {"models_dir": str(tmp_path)}
    assert load_settings()[0].models_dir == str(tmp_path)
    assert client.get("/api/doctor").json()["models_dir"] == str(tmp_path)


def test_settings_put_expands_home(client, monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / "models").mkdir()
    r = client.put("/api/settings", json={"models_dir": "~/models"})
    assert r.json() == {"models_dir": str(tmp_path / "models")}


def test_setup_validation(client, studio_root):
    assert client.post("/api/setup/nope", json={}).status_code == 404
    r = client.post("/api/setup/models", json={})
    assert r.status_code == 409 and "set the models folder first" in r.json()["error"]
    client.put("/api/settings", json={"models_dir": str(studio_root)})
    assert client.post("/api/setup/models", json={"templates": ["nope"]}).status_code == 400
    assert client.post("/api/setup/models", json={"templates": "x"}).status_code == 400
    assert client.post("/api/setup/stable-audio", json={"project": {"kind": "film", "name": "nope"}}).status_code == 404


def test_setup_job_runs_in_its_own_lane(make_client, studio_root, tmp_path):
    main = JobRunner(studio_root)
    with make_client(runner=main) as c:
        c.put("/api/settings", json={"models_dir": str(tmp_path)})
        slow = c.app.state.runner
        from studio.jobs import Job
        import uuid
        blocker = Job(id="j" + uuid.uuid4().hex[:12], kind="film.preview", project={"kind": "film", "name": "x"},
                      target={}, label="slow", argv=[sys.executable, "-c", "import time; time.sleep(30)"],
                      created=time.time())
        slow.submit(blocker)
        wait(lambda: slow.get(blocker.id).state == "running")
        r = c.post("/api/setup/models", json={"templates": ["qwen_edit_2511_lightning_2x"]})
        assert r.status_code == 201
        job = r.json()
        assert job["project"] is None and job["kind"] == "setup.models"
        assert job["label"].startswith("Download models (≈ ") and job["label"].endswith(" GB)")
        assert job["argv"][1:5] == ["-m", "acs", "setup", "models"]
        assert "--template" in job["argv"] and "qwen_edit_2511_lightning_2x" in job["argv"]
        done = wait(lambda: next((j for j in c.get("/api/jobs").json()
                                  if j["id"] == job["id"] and j["state"] not in ("queued", "running")), None))
        assert done["state"] == "done", c.get(f"/api/jobs/{job['id']}/log").text
        assert (tmp_path / "upscale_models" / "RealESRGAN_x2.pth").is_file()
        assert slow.get(blocker.id).state == "running"                  # the project lane was never blocked
        assert "fetched" in c.get(f"/api/jobs/{job['id']}/log").text
        ids = [j["id"] for j in c.get("/api/jobs").json()]
        assert job["id"] in ids and blocker.id in ids
        c.delete(f"/api/jobs/{blocker.id}")
        row = next(x for x in c.get("/api/doctor").json()["checks"]
                   if x["id"] == "models:qwen_edit_2511_lightning_2x")
        assert row["status"] == "ok"                                     # cache cleared when the job ended


def test_cancel_a_setup_job(make_client, studio_root):
    with make_client() as c:
        sr = c.app.state.setup_runner
        from studio.jobs import Job
        import uuid
        j = Job(id="j" + uuid.uuid4().hex[:12], kind="setup.ffmpeg", project=None, target={}, label="install ffmpeg",
                argv=[sys.executable, "-c", "import time; time.sleep(30)"], created=time.time())
        sr.submit(j)
        wait(lambda: sr.get(j.id).state == "running")
        assert c.delete(f"/api/jobs/{j.id}").status_code == 200
        assert wait(lambda: sr.get(j.id).state == "cancelled")


def test_setup_jobs_publish_no_project_changed(make_client):
    with make_client() as c:
        hub = c.app.state.hub
        seen = []
        real = hub.publish
        hub.publish = lambda kind, data: (seen.append(kind), real(kind, data))
        r = c.post("/api/setup/ffmpeg", json={})
        assert r.status_code == 201
        wait(lambda: any(j["id"] == r.json()["id"] and j["state"] == "done" for j in c.get("/api/jobs").json()))
        assert "job_updated" in seen and "project_changed" not in seen


def test_stable_audio_uses_the_project_runtime(client, studio_root, tmp_path):
    import yaml
    init_project(studio_root / "films" / "f", "F", blank=True)
    cfg = yaml.safe_load((studio_root / "films" / "f" / "film.yaml").read_text())
    cfg.setdefault("sound", {})["runtime"] = str(tmp_path / "rt")      # a blank film.yaml has no sound section
    (studio_root / "films" / "f" / "film.yaml").write_text(yaml.safe_dump(cfg))
    job = client.post("/api/setup/stable-audio", json={"project": {"kind": "film", "name": "f"}}).json()
    assert job["argv"][-2:] == ["--dir", str(tmp_path / "rt")]
    assert job["label"] == "Install Stable Audio"


def test_doctor_cache_clears_before_job_updated(make_client):
    with make_client() as c:
        hub, cache = c.app.state.hub, c.app.state.doctor_cache
        c.get("/api/doctor")
        assert cache._items
        cached_at_end = []
        real = hub.publish

        def publish(kind, data):
            if kind == "job_updated" and data["state"] in ("done", "failed", "cancelled"):
                cached_at_end.append(bool(cache._items))
            real(kind, data)

        hub.publish = publish
        r = c.post("/api/setup/ffmpeg", json={})
        wait(lambda: any(j["id"] == r.json()["id"] and j["state"] == "done" for j in c.get("/api/jobs").json()))
        wait(lambda: cached_at_end)
        assert cached_at_end == [False]                                  # cleared before the web hears of the end


def test_stable_audio_machine_runtime_is_read_at_call_time(client, monkeypatch, tmp_path):
    monkeypatch.setattr(doctor, "MACHINE_SOUND_RUNTIME", str(tmp_path / "sa3"))
    job = client.post("/api/setup/stable-audio", json={}).json()
    assert job["argv"][-2:] == ["--dir", str(tmp_path / "sa3")]


def test_voice_machine_runtime_is_read_at_call_time(client, monkeypatch, tmp_path):
    monkeypatch.setattr(doctor.MACHINE_AUDIO, "runtime", str(tmp_path / "qv"))
    job = client.post("/api/setup/voice", json={}).json()
    assert job["argv"][-4:] == ["setup", "voice", "--dir", str(tmp_path / "qv")]
    assert job["label"] == "Install the voice runtime"


def test_voice_uses_the_film_and_story_runtime(client, studio_root, tmp_path):
    import yaml
    init_project(studio_root / "films" / "f", "F", blank=True)
    p = studio_root / "films" / "f" / "film.yaml"
    cfg = yaml.safe_load(p.read_text())
    cfg.setdefault("audio", {})["runtime"] = str(tmp_path / "rt")
    p.write_text(yaml.safe_dump(cfg))
    job = client.post("/api/setup/voice", json={"project": {"kind": "film", "name": "f"}}).json()
    assert job["argv"][-2:] == ["--dir", str(tmp_path / "rt")]


def test_malformed_custom_manifest_is_400_not_404(client, studio_root, tmp_path):
    client.put("/api/settings", json={"models_dir": str(tmp_path)})
    init_project(studio_root / "films" / "f", "F", blank=True)
    wf = studio_root / "films" / "f" / "workflows"
    wf.mkdir(exist_ok=True)
    (wf / "mine.json").write_text("{}")
    (wf / "mine.manifest.yaml").write_text(
        "kind: image\nworkflow: mine.json\nrequires:\n  models:\n    - {node: X, input: y, file: m.safetensors}\n")
    r = client.post("/api/setup/models", json={"templates": ["mine"], "project": {"kind": "film", "name": "f"}})
    assert r.status_code == 400, r.text
    assert client.post("/api/setup/nope", json={}).status_code == 404


def test_doctor_cache_drops_a_result_computed_across_a_clear():
    from studio.doctor_cache import DoctorCache
    cache = DoctorCache()
    assert cache.get("k", lambda: (cache.clear(), [{"old": 1}])[1]) == [{"old": 1}]   # the caller still gets it
    assert cache.get("k", lambda: [{"new": 1}]) == [{"new": 1}]                      # but it was not stored


# --- model sets: the stories setup, the film models -------------------------------------------------------------

def test_setup_stories_route_needs_confirm(client, studio_root, tmp_path, monkeypatch):
    from filmkit.comfy.templates import BUILTIN_DIR
    from filmkit.modelsets import (STABLE_AUDIO_BYTES, STORY_SET, VOICE_RUNTIME_BYTES, download_line, minutes_for,
                                   set_bytes)
    monkeypatch.setattr(doctor.MACHINE_AUDIO, "runtime", str(tmp_path / "voice"))
    monkeypatch.setattr(doctor, "MACHINE_SOUND_RUNTIME", str(tmp_path / "sa"))
    r = client.post("/api/setup/stories", json={"confirm": True})
    assert r.status_code == 409 and "set the models folder first" in r.json()["error"]
    models = tmp_path / "models"
    models.mkdir()
    client.put("/api/settings", json={"models_dir": str(models)})
    r = client.post("/api/setup/stories", json={})
    assert r.status_code == 409
    body = r.json()
    assert body["needs_confirm"] is True
    story = set_bytes(STORY_SET, [BUILTIN_DIR], models)
    assert body["bytes"] == story + VOICE_RUNTIME_BYTES + STABLE_AUDIO_BYTES       # neither runtime installed
    assert body["minutes"] == minutes_for(body["bytes"]) > 0
    assert body["error"] == download_line(body["bytes"])
    assert client.get("/api/jobs").json() == []                           # nothing queued before the confirm
    r = client.post("/api/setup/stories", json={"confirm": True})
    assert r.status_code == 201, r.text
    out = r.json()
    assert out["bytes"] == body["bytes"] and out["minutes"] == body["minutes"]
    assert [j["kind"] for j in out["jobs"]] == ["setup.models", "setup.voice", "setup.stable-audio"]
    assert "--films" not in out["jobs"][0]["argv"] and "--template" not in out["jobs"][0]["argv"]
    queued = {j["id"] for j in client.get("/api/jobs").json()}
    assert {j["id"] for j in out["jobs"]} <= queued
    for exe in (tmp_path / "voice" / ".venv" / "bin" / "python", tmp_path / "sa" / ".venv" / "bin" / "stable-audio"):
        exe.parent.mkdir(parents=True, exist_ok=True)
        exe.write_text("#!/bin/sh\n")
    body = client.post("/api/setup/stories", json={}).json()
    assert body["bytes"] == story and body["minutes"] == minutes_for(story)             # both installed


def test_settings_put_keeps_the_projects_folder(client, tmp_path):
    from filmkit.settings import MachineSettings, save_settings
    save_settings(MachineSettings(projects_dir=str(tmp_path / "projects")))
    assert client.put("/api/settings", json={"models_dir": str(tmp_path)}).status_code == 200
    s = load_settings()[0]
    assert s.projects_dir == str(tmp_path / "projects") and s.models_dir == str(tmp_path)


def test_models_job_with_films(client, tmp_path):
    client.put("/api/settings", json={"models_dir": str(tmp_path)})
    job = client.post("/api/setup/models", json={"films": True}).json()
    assert job["argv"][-1] == "--films" and "--template" not in job["argv"]
    assert client.post("/api/setup/models", json={"films": "yes"}).status_code == 400


def test_film_doctor_says_when_the_film_models_are_missing(client, studio_root, tmp_path):
    from filmkit.comfy.templates import BUILTIN_DIR
    from filmkit.modelsets import FILM_SET, STORY_SET, minutes_for, set_bytes
    init_project(studio_root / "films" / "f", "F", blank=True)
    assert client.get("/api/films/f/doctor").json()["film_models"] is None      # no models folder: can't tell
    models = tmp_path / "models"
    models.mkdir()
    client.put("/api/settings", json={"models_dir": str(models)})
    fm = client.get("/api/films/f/doctor").json()["film_models"]
    n = set_bytes((*STORY_SET, *FILM_SET), [BUILTIN_DIR], models)
    assert fm == {"bytes": n, "minutes": minutes_for(n)}


def test_machine_doctor_sees_the_studio_root(client, studio_root):
    init_project(studio_root / "films" / "f", "F", blank=True)
    ids = [c["id"] for c in client.get("/api/doctor?fresh=1").json()["checks"]]
    assert "models:wan22_i2v_14b_lightning" in ids and "memory" in ids and "disk" in ids


def test_gguf_nodes_job_passes_the_folder(client, tmp_path):
    job = client.post("/api/setup/gguf-nodes", json={"dir": str(tmp_path)}).json()
    assert job["argv"][-4:] == ["setup", "gguf-nodes", "--comfy", str(tmp_path)]
    assert client.post("/api/setup/gguf-nodes", json={"dir": 3}).status_code == 400


def test_gguf_nodes_relative_dir_is_422(client):
    r = client.post("/api/setup/gguf-nodes", json={"dir": "relative/folder"})
    assert r.status_code == 422 and "dir" in r.json()["fields"]


def test_settings_put_saves_the_projects_folder(client, tmp_path):
    from filmkit.settings import MachineSettings, save_settings
    save_settings(MachineSettings(models_dir=str(tmp_path)))
    r = client.put("/api/settings", json={"projects_dir": str(tmp_path / "acs") + "/"})
    assert r.status_code == 200 and r.json() == {"projects_dir": str(tmp_path / "acs")}
    s = load_settings()[0]
    assert s.projects_dir == str(tmp_path / "acs") and s.models_dir == str(tmp_path)    # merged, models kept
    assert client.get("/api/doctor").json()["projects_dir"] == str(tmp_path / "acs")
    both = client.put("/api/settings", json={"projects_dir": str(tmp_path), "models_dir": str(tmp_path)})
    assert both.json() == {"projects_dir": str(tmp_path), "models_dir": str(tmp_path)}


def test_settings_put_refuses_a_bad_projects_folder(client, tmp_path):
    (tmp_path / "file.txt").write_text("x")
    for bad in (str(tmp_path / "file.txt"), str(tmp_path / "no" / "such" / "place"), "  ", 5, "stories-here",
                "./x", str(tmp_path) + "/a\x00b"):
        r = client.put("/api/settings", json={"projects_dir": bad})
        assert r.status_code == 422 and "projects_dir" in r.json()["fields"], bad
    assert load_settings()[0].projects_dir is None
    r = client.put("/api/settings", json={"projects_dir": str(tmp_path / "file.txt"), "models_dir": str(tmp_path)})
    assert r.status_code == 422 and load_settings()[0].models_dir is None              # nothing saved on a bad field


def test_doctor_shows_the_default_projects_folder(client, monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    assert client.get("/api/doctor").json()["projects_dir"] == str(tmp_path / "Movies" / "Agentic Cinema Studio")


def test_settings_put_refuses_a_relative_or_nul_models_folder(client, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "models").mkdir()
    for bad in ("models", "./models", str(tmp_path) + "/models\x00"):
        r = client.put("/api/settings", json={"models_dir": bad})
        assert r.status_code == 422 and "models_dir" in r.json()["fields"], bad
    assert load_settings()[0].models_dir is None
