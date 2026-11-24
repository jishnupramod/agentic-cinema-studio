"""End-to-end smoke for the pipeline chain: a scaffolded film is driven through the chain with real
subprocesses under the fakes (FILMKIT_FAKE, FILMKIT_FAKE_BRAIN, FILMKIT_FAKE_VOICE, ACS_FAKE_SOUND).

The fake brain drafts one shot with no characters, so under the fakes sheets is `done` with nothing to
draw and voices and dialogue are `off` (no spoken lines); the chain passes them without running a job. Everything else runs: breakdown,
keyframes (approve recommended), videos (approve recommended), sound plan and make, preview and export.
The furthest stage reached is export, and the chain ends `finished`. Sound under the fakes needs no
Stable Audio (the plan has nothing to render)."""
import time

from fastapi.testclient import TestClient

from filmkit.scaffold import init_project
from studio.app import create_app
from studio.jobs import JobRunner

from .conftest import KEY

SCRIPT = """# Smoke

INT. COTTAGE - MORNING

HERO opens the front door and looks up at the sky.

FRIEND runs up and hands HERO a folded map.

FRIEND
Look what I found!

HERO
Let's go together.
"""


def wait(fn, what, timeout=90):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        v = fn()
        if v:
            return v
        time.sleep(0.15)
    raise AssertionError(f"timed out waiting for {what}")


def test_chain_runs_film_through_the_fakes(studio_root, monkeypatch):
    # ACS_FAKE_SOUND too: `acs film sound make` runs in a subprocess, where the conftest's ready Stable Audio
    # doesn't reach, and it must not need a real one
    for k in ("FILMKIT_FAKE", "FILMKIT_FAKE_BRAIN", "FILMKIT_FAKE_VOICE", "ACS_FAKE_SOUND"):
        monkeypatch.setenv(k, "1")
    film = studio_root / "films" / "smoke"
    init_project(film, "Smoke", blank=True)
    (film / "script.md").write_text(SCRIPT)
    runner = JobRunner(studio_root)
    app = create_app(studio_root, KEY, port=8787, runner=runner)
    try:
        with TestClient(app, base_url="http://127.0.0.1:8787") as c:
            c.cookies.set("studio_key_8787", KEY)

            ran, approved = [], []

            def tail(job_id):
                return c.get(f"/api/jobs/{job_id}/log").text[-1200:]

            def diag(chain):
                out = [f"chain: {chain}", f"ran so far: {ran}", f"approved so far: {approved}"]
                seen = set()
                for h in chain.get("history") or []:
                    seen.add(h["job_id"])
                    out.append(f"--- {h['command']} ({h['state']}) log tail:\n{tail(h['job_id'])}")
                if chain.get("job_id") and chain["job_id"] not in seen:
                    out.append(f"--- current job {chain['job_id']} log tail:\n{tail(chain['job_id'])}")
                return "\n".join(out)

            def wait_with_diag(fn, what, timeout, job_id=None):
                try:
                    return wait(fn, what, timeout)
                except AssertionError as e:
                    chain = c.get("/api/films/smoke/chain").json()
                    extra = f"\n--- job {job_id} log tail:\n{tail(job_id)}" if job_id else ""
                    raise AssertionError(f"{e}\n{diag(chain)}{extra}") from None

            def run_chain():
                r = c.post("/api/films/smoke/chain")
                assert r.status_code == 201, r.text
                def settled():
                    ch = c.get("/api/films/smoke/chain").json()
                    return ch if ch["state"] != "running" else None
                return wait_with_diag(settled, "chain to settle", 100)

            def stages():
                return c.get("/api/films/smoke/stages").json()

            chain = None
            for i in range(12):
                chain = run_chain()
                ran += [h["command"] for h in chain["history"]]
                if chain["state"] != "waiting":
                    break
                st = stages()
                row = next((r for r in st["stages"] if r.get("approve_job")), None)
                assert row is not None, "chain waits but no stage offers an approve job\n" + diag(chain)
                if i == 0:
                    assert row["id"] == "keyframes", f"first stop is at {row['id']}, not keyframes\n" + diag(chain)
                    assert ran == ["acs film breakdown", "acs film direct keyframes"], diag(chain)
                approved.append(row["id"])
                r = c.post("/api/jobs", json={"project": {"kind": "film", "name": "smoke"},
                                              "job": row["approve_job"], "target": {}, "options": {}})
                assert r.status_code == 201, r.text + "\n" + diag(chain)
                jid = r.json()["id"]
                job = wait_with_diag(lambda: next((j for j in c.get("/api/jobs").json() if j["id"] == jid
                                                   and j["state"] not in ("queued", "running")), None),
                                     "approve job", 90, job_id=jid)
                assert job["state"] == "done", diag(chain) + f"\n--- approve job log tail:\n{tail(jid)}"
            assert chain["state"] == "finished", diag(chain)
            assert all(h["state"] == "done" for h in chain["history"]), diag(chain)
            assert ran[0] == "acs film breakdown", f"ran={ran}\n" + diag(chain)
            for cmd in ("acs film direct keyframes", "acs film direct videos", "acs film sound make",
                        "acs film preview", "acs film export"):
                assert cmd in ran, f"{cmd} never ran: {ran}\n" + diag(chain)
            assert approved == ["keyframes", "videos"], f"approved={approved}\n" + diag(chain)
            states = {r["id"]: r["state"] for r in stages()["stages"]}
            assert states["keyframes"] == states["videos"] == states["export"] == "done", \
                f"states={states}\n" + diag(chain)
    finally:
        runner.stop()
