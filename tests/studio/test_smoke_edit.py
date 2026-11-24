"""End-to-end smoke for editing: a scaffolded film is driven to `finished` under the fakes, two shots are
added (one chained after the first shot, one plain), all are approved, then the first shot's action is edited
through the PATCH route. Keyframes shows "1 stale", the chain redoes that shot; once its new video is approved
the chained shot is re-chained and redone, the plain shot's approved video is untouched, and the chain ends
`finished` after export."""
from fastapi.testclient import TestClient

from filmkit.models import Status
from filmkit.project import Project, rewrite_shots
from filmkit.scaffold import init_project
from studio.app import create_app
from studio.jobs import JobRunner

from .conftest import KEY
from .test_smoke_chain import SCRIPT, wait


def test_edit_makes_one_shot_stale_and_run_redoes_only_it(studio_root, monkeypatch):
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

            def tail(job_id):
                return c.get(f"/api/jobs/{job_id}/log").text[-1200:]

            def run_to_finished():
                """Run the chain, approving recommended takes whenever it waits. Returns the stage ids approved
                and the commands that ran."""
                approved, ran = [], []
                for _ in range(12):
                    r = c.post("/api/films/smoke/chain")
                    assert r.status_code == 201, r.text
                    chain = wait(lambda: (lambda ch: ch if ch["state"] != "running" else None)(
                        c.get("/api/films/smoke/chain").json()), "chain to settle", 100)
                    ran += [h["command"] for h in chain["history"]]
                    if chain["state"] != "waiting":
                        break
                    row = next((r for r in c.get("/api/films/smoke/stages").json()["stages"]
                                if r.get("approve_job")), None)
                    assert row is not None, f"chain waits but no stage offers an approve job: {chain}"
                    approved.append(row["id"])
                    r = c.post("/api/jobs", json={"project": {"kind": "film", "name": "smoke"},
                                                  "job": row["approve_job"], "target": {}, "options": {}})
                    assert r.status_code == 201, r.text
                    jid = r.json()["id"]
                    job = wait(lambda: next((j for j in c.get("/api/jobs").json() if j["id"] == jid
                                             and j["state"] not in ("queued", "running")), None), "approve job", 90)
                    assert job["state"] == "done", tail(jid)
                assert chain["state"] == "finished", f"chain={chain} ran={ran}"
                return approved, ran

            run_to_finished()

            # two shots copied from the first: one chained after it, one plain that stays untouched
            def add_shots(shots):
                def copy(shot_id, **update):
                    twin = shots[0].model_copy(deep=True, update={"id": shot_id, "status": Status.planned,
                                                                  **update})
                    twin.approved.keyframe = twin.approved.video = None
                    twin.approved.dialogue = None
                    return twin
                return [shots[0], copy("s01_sh98", start_from="previous_shot"), *shots[1:], copy("s01_sh99")]
            rewrite_shots(film, add_shots)
            approved, ran = run_to_finished()
            assert approved == ["keyframes", "videos"], approved
            p = Project.load(film)
            first, chained, second = p.shots[0], p.shots[1], p.shots[-1]
            assert chained.start_from == "previous_shot" and second.id == "s01_sh99"
            assert chained.approved.video and second.approved.video, "added shots should have approved videos"
            before = {s.id: s.approved.video for s in p.shots}
            stages = {r["id"]: r for r in c.get("/api/films/smoke/stages").json()["stages"]}
            assert stages["keyframes"]["state"] == "done"

            # edit the first shot's action
            r = c.patch(f"/api/films/smoke/shots/{first.id}",
                        json={"set": {"action": first.action + " Then a bird lands."},
                              "expect": {"action": first.action}})
            assert r.status_code == 200, r.text
            effects = r.json()["effects"]
            assert any(first.id in e and "keyframe" in e for e in effects), effects
            assert not any(second.id in e or chained.id in e for e in effects), effects

            st = {r["id"]: r for r in c.get("/api/films/smoke/stages").json()["stages"]}
            assert st["keyframes"]["state"] == "ready", st["keyframes"]
            assert "1 stale" in st["keyframes"]["detail"], st["keyframes"]

            # Run: keyframes redone for that shot only, then it waits for you
            r = c.post("/api/films/smoke/chain")
            assert r.status_code == 201, r.text
            chain = wait(lambda: (lambda ch: ch if ch["state"] != "running" else None)(
                c.get("/api/films/smoke/chain").json()), "chain to settle", 100)
            assert chain["state"] == "waiting", chain
            st = {r["id"]: r for r in c.get("/api/films/smoke/stages").json()["stages"]}
            assert st["keyframes"]["state"] == "needs_you", st["keyframes"]

            # approve the recommended takes, then the chain finishes
            ran_cmds = [h["command"] for h in chain["history"]]
            row = st["keyframes"]
            for _ in range(10):
                rr = c.post("/api/jobs", json={"project": {"kind": "film", "name": "smoke"},
                                               "job": row["approve_job"], "target": {}, "options": {}})
                assert rr.status_code == 201, rr.text
                jid = rr.json()["id"]
                job = wait(lambda: next((j for j in c.get("/api/jobs").json() if j["id"] == jid
                                         and j["state"] not in ("queued", "running")), None), "approve job", 90)
                assert job["state"] == "done", tail(jid)
                r = c.post("/api/films/smoke/chain")
                assert r.status_code == 201, r.text
                chain = wait(lambda: (lambda ch: ch if ch["state"] != "running" else None)(
                    c.get("/api/films/smoke/chain").json()), "chain to settle", 100)
                ran_cmds += [h["command"] for h in chain["history"]]
                if chain["state"] != "waiting":
                    break
                row = next(r for r in c.get("/api/films/smoke/stages").json()["stages"] if r.get("approve_job"))
            assert chain["state"] == "finished", chain
            assert "acs film direct videos" in ran_cmds, ran_cmds
            after = Project.load(film)
            now = {s.id: s.approved.video for s in after.shots}
            assert now[second.id] == before[second.id], (before, now)
            assert now[first.id] and now[first.id] != before[first.id], (before, now)
            assert now[chained.id] and now[chained.id] != before[chained.id], (before, now)
            states = {r["id"]: r["state"] for r in c.get("/api/films/smoke/stages").json()["stages"]}
            assert states["keyframes"] == states["videos"] == states["export"] == "done", states
    finally:
        runner.stop()


def test_story_pronunciation_makes_exactly_the_lines_using_the_word_stale(studio_root, client):
    """A story check: a pronunciation added through PATCH /settings names exactly the lines that use the word in
    its effects, and the Voice stage counts them as stale work."""
    from storykit.models import Beat, Line, Storyboard
    from storykit.project import StoryProject
    from storykit.voice import current_line_hash

    from .test_edits_story import story
    from .test_views_story import line_take

    root = story(studio_root)
    p = StoryProject.load(root)
    p.save_storyboard(Storyboard(script_hash="x", beats=[
        Beat(id="b001", kind="image", picture="a city", lines=[Line(speaker="narrator", text="We left Kyiv."),
                                                               Line(speaker="narrator", text="It rained.")]),
        Beat(id="b002", kind="image", picture="a train", lines=[Line(speaker="narrator", text="Kyiv was far.")]),
    ]))
    for beat in p.storyboard().beats:
        for n, _ in enumerate(beat.lines, 1):
            line_take(p, beat.id, n, "t001", inputs_hash=current_line_hash(p, beat, n))

            def pick(b, n=n):
                b.lines[n - 1].take = "t001"
            p.update_beat(beat.id, pick)

    def voice():
        return next(s for s in client.get("/api/stories/fall/stages").json()["stages"] if s["id"] == "voice")

    assert (voice()["state"], voice()["detail"]) == ("done", "3 of 3 lines voiced")
    r = client.patch("/api/stories/fall/settings", json={"set": {"pronounce": {"Kyiv": "keev"}},
                                                         "expect": {"pronounce": {}}})
    assert r.status_code == 200, r.text
    effects = r.json()["effects"]
    assert len(effects) == 2, effects
    assert effects[0].startswith("b001: line 1 is now stale") and effects[1].startswith("b002: line 1 is now stale")
    st = voice()
    assert (st["state"], st["job"]) == ("ready", "story.voice"), st
    assert st["detail"] == "1 of 3 lines voiced · 2 stale", st
