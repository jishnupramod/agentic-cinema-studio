import shutil

import yaml

from filmkit.audio.takes import DialogueTake, dialogue_dir, write_dialogue_take
from filmkit.brain import Check, Problem, Review, write_review
from filmkit.models import Status, TakeRecord
from filmkit.project import Project

from ..conftest import approve_videos, build_project
from .helpers import snapshot


def make_film(root, shots=None):
    build_project(root)
    return approve_videos(root, shots)


def test_film_view_lists_shots_with_status_and_thumb(studio_root, client):
    make_film(studio_root / "films" / "cottage", ["s01_sh01"])
    v = client.get("/api/films/cottage").json()
    assert (v["name"], v["title"], v["fps"], v["width"], v["height"]) == ("cottage", "Test Film", 16, 320, 192)
    assert v["sound_line"] == "sound: no sound plan yet"
    assert v["status_line"] == "1/3 shots approved"
    rows = {r["id"]: r for r in v["shots"]}
    assert [r["id"] for r in v["shots"]] == ["s01_sh01", "s01_sh02", "s02_sh01"]
    assert rows["s01_sh01"]["status"] == "approved" and rows["s01_sh02"]["status"] == "keyframe_ready"
    assert rows["s01_sh01"]["thumb"].startswith("/media/film/cottage/") and rows["s01_sh01"]["thumb"].endswith(".png")
    assert rows["s01_sh02"]["thumb"] is None and rows["s01_sh02"]["flags"] == ["needs_you"]
    assert rows["s01_sh01"]["flags"] == []
    assert client.get(rows["s01_sh01"]["thumb"]).status_code == 200


def test_shot_detail_has_takes_reviews_and_dialogue(studio_root, client):
    root = studio_root / "films" / "cottage"
    p = make_film(root, ["s01_sh01"])
    write_review(p, Review(take_id="k001", shot_id="s01_sh01", verdict="pass", checks={"identity": Check(ok=True)},
                           problems=[Problem(severity="minor", what="scarf too long")], summary="Looks right."))
    dd = dialogue_dir(root, "s01_sh01")
    (dd / "d001.wav").write_bytes(b"RIFF")
    write_dialogue_take(root, DialogueTake(take_id="d001", shot_id="s01_sh01", outcome="ok", file="d001.wav",
                                           speaker="mira", text="Look!", engine="omnivoice", verdict="pass",
                                           wer=0.0, transcript="look", duration=0.5))
    p.update_shot("s01_sh01", lambda s: setattr(s.approved, "dialogue", "d001"))
    d = client.get("/api/films/cottage/shots/s01_sh01").json()
    assert d["id"] == "s01_sh01" and d["characters"] == ["mira"] and d["location"] == "lighthouse"
    assert d["dialogue"] is None and d["sound_here"] == []
    assert d["approved"] == {"keyframe": "k001", "video": "v001", "dialogue": "d001"}
    k = d["keyframes"][0]
    assert k["id"] == "k001" and k["approved"] and not k["missing"] and k["outcome"] == "ok"
    assert k["review"] == {"verdict": "pass", "summary": "Looks right.", "problems": ["scarf too long"]}
    assert d["videos"][0]["id"] == "v001" and d["videos"][0]["approved"] and d["videos"][0]["review"] is None
    dt = d["dialogue_takes"][0]
    assert dt["id"] == "d001" and dt["verdict"] == "pass" and dt["approved"] and dt["file"].endswith("d001.wav")
    assert client.get(dt["file"]).status_code == 200


def test_take_with_missing_file_is_listed_as_missing(studio_root, client):
    root = studio_root / "films" / "cottage"
    make_film(root, ["s01_sh01"])
    (root / "takes" / "s01_sh01" / "video" / "v001.mp4").unlink()
    r = client.get("/api/films/cottage/shots/s01_sh01")
    assert r.status_code == 200
    v = r.json()["videos"][0]
    assert v["missing"] is True and v["file"] is None and v["approved"]


def test_unknown_shot_is_404(studio_root, client):
    make_film(studio_root / "films" / "cottage", ["s01_sh01"])
    assert client.get("/api/films/cottage/shots/nope").status_code == 404
    assert client.get("/api/films/nope").status_code == 404
    assert client.get("/api/films/nope/preview").status_code == 404


def test_needs_you_flag(studio_root, client):
    root = studio_root / "films" / "cottage"
    build_project(root)
    p = Project.load(root)
    d = p.take_dir("s01_sh01", "keyframe")
    for tid in ("k001", "k002"):
        (d / f"{tid}.png").write_bytes(b"x")
        p.write_take(TakeRecord(take_id=tid, shot_id="s01_sh01", outcome="ok", file=f"{tid}.png"))
    p.update_shot("s01_sh01", lambda s: setattr(s, "status", Status.keyframe_ready))
    rows = {r["id"]: r for r in client.get("/api/films/cottage").json()["shots"]}
    assert rows["s01_sh01"]["flags"] == ["needs_you"]
    p.update_shot("s01_sh01", lambda s: setattr(s.approved, "keyframe", "k002"))
    rows = {r["id"]: r for r in client.get("/api/films/cottage").json()["shots"]}
    assert "needs_you" not in rows["s01_sh01"]["flags"]     # (a hand-made take has no basis, so it is stale)


def test_failed_and_running_flags(studio_root, make_client):
    root = studio_root / "films" / "cottage"
    build_project(root)
    p = Project.load(root)
    p.write_take(TakeRecord(take_id="k001", shot_id="s01_sh01", outcome="failed", error="boom"))

    class Runner:
        def running_targets(self, kind, name):
            return {"s01_sh02"} if (kind, name) == ("film", "cottage") else set()

    rows = {r["id"]: r for r in make_client(runner=Runner()).get("/api/films/cottage").json()["shots"]}
    assert rows["s01_sh01"]["flags"] == ["failed"] and rows["s01_sh02"]["flags"] == ["running"]


def test_preview_view(studio_root, client):
    root = studio_root / "films" / "cottage"
    make_film(root, ["s01_sh01"])
    assert client.get("/api/films/cottage/preview").json() == {"file": None, "rendered": None}
    (root / "export").mkdir()
    (root / "export" / "preview.mp4").write_bytes(b"mp4")
    v = client.get("/api/films/cottage/preview").json()
    assert v["file"] == "/media/film/cottage/export/preview.mp4"
    assert v["rendered"] == (root / "export" / "preview.mp4").stat().st_mtime


def test_sound_here_lists_cues_for_the_shot(studio_root, client):
    root = studio_root / "films" / "cottage"
    make_film(root, ["s01_sh01"])
    (root / "sound.yaml").write_text(yaml.safe_dump({
        "ambience": [{"id": "a01", "first": "s01_sh01", "last": "s01_sh02", "prompt": "wind"}],
        "effects": [{"id": "e01", "shot": "s01_sh01", "seconds": 2, "prompt": "door"},
                    {"id": "e02", "shot": "s02_sh01", "seconds": 2, "prompt": "step"}]}))
    sh = client.get("/api/films/cottage/shots/s01_sh01").json()["sound_here"]
    assert [(c["id"], c["kind"], c["prompt"]) for c in sh] == [("a01", "ambience", "wind"), ("e01", "effect", "door")]
    assert all(c["state"] for c in sh)
    assert [c["id"] for c in client.get("/api/films/cottage/shots/s02_sh01").json()["sound_here"]] == ["e02"]


def test_views_never_write_into_projects(studio_root, client):
    root = studio_root / "films" / "cottage"
    build_project(root)
    shutil.rmtree(root / "takes", ignore_errors=True)
    before = snapshot(studio_root)
    assert client.get("/api/films/cottage").status_code == 200
    assert client.get("/api/films/cottage/shots/s01_sh02").status_code == 200
    assert client.get("/api/films/cottage/preview").status_code == 200
    assert snapshot(studio_root) == before


def test_stale_shot_has_flag_and_reasons(studio_root, client):
    root = studio_root / "films" / "cottage"
    make_film(root, ["s01_sh01"])
    assert client.get("/api/films/cottage/shots/s01_sh01").json()["stale"] == {}
    shots = yaml.safe_load((root / "shots.yaml").read_text())
    shots[0]["action"] = "Mira turns away"
    (root / "shots.yaml").write_text(yaml.safe_dump(shots, sort_keys=False))
    rows = {r["id"]: r for r in client.get("/api/films/cottage").json()["shots"]}
    assert rows["s01_sh01"]["flags"] == ["stale"] and rows["s02_sh01"]["flags"] == []
    d = client.get("/api/films/cottage/shots/s01_sh01").json()
    assert d["stale"] == {"keyframe": "action or camera changed", "video": "its keyframe is stale"}
    # a new keyframe made for the edited shot waits for you, as in the Keyframes stage
    from filmkit.backends.fake import FakeBackend
    from filmkit.brain.fake import FakeBrain
    from filmkit.director import direct_keyframes
    direct_keyframes(Project.load(root), FakeBackend(), FakeBrain(), shot_ids=["s01_sh01"], seed=1,
                     log=lambda *a: None)
    rows = {r["id"]: r for r in client.get("/api/films/cottage").json()["shots"]}
    assert rows["s01_sh01"]["flags"] == ["needs_you", "stale"]
    assert rows["s01_sh01"]["needs_you"] and rows["s01_sh01"]["waiting"] == "keyframe"
    assert rows["s01_sh01"]["note"] != "approved ✓"                                   # about the new keyframe
    assert [f["path"] for f in d["edit"]] == ["action", "camera", "duration", "dialogue", "characters", "location"]


def test_shot_rows_carry_line_note_and_needs_you(studio_root, client):
    root = studio_root / "films" / "cottage"
    p = make_film(root, ["s01_sh01"])
    rows = {r["id"]: r for r in client.get("/api/films/cottage").json()["shots"]}
    pick = lambda r: (r["line"], r["note"], r["needs_you"], r["waiting"])   # noqa: E731
    # fully approved: approved, whatever minor notes its review had
    assert pick(rows["s01_sh01"]) == ("Mira looks out of the window", "approved ✓", False, None)
    # waiting on a keyframe pick, nothing reviewed yet
    assert pick(rows["s01_sh02"]) == ("Tom enters and waves", None, True, "keyframe")
    newest = [t for t in p.list_takes("s01_sh02", "keyframe") if t.outcome == "ok"][-1].take_id
    write_review(p, Review(take_id=newest, shot_id="s01_sh02", verdict="fail", checks={"identity": Check(ok=False)},
                           problems=[Problem(severity="blocker", what="Tom has no coat. Add the green coat.")],
                           summary="Wrong coat."))
    write_review(p, Review(take_id="v001", shot_id="s01_sh01", verdict="pass", checks={"identity": Check(ok=True)},
                           problems=[Problem(severity="minor", what="A little dark; fine.")], summary="Good."))
    rows = {r["id"]: r for r in client.get("/api/films/cottage").json()["shots"]}
    assert rows["s01_sh02"]["note"] == "Tom has no coat." and rows["s01_sh02"]["needs_you"]
    assert rows["s01_sh01"]["note"] == "approved ✓"


def test_shot_waiting_kind_follows_the_stage(studio_root, client):
    """An approved keyframe with no video yet is not "approved ✓"; once a video take waits, Redraw means video."""
    from filmkit.backends.fake import FakeBackend
    from filmkit.pipeline import run_videos
    from filmkit.state import approve
    root = studio_root / "films" / "cottage"
    p = make_film(root, ["s01_sh01"])
    k = [t for t in p.list_takes("s01_sh02", "keyframe") if t.outcome == "ok"][-1].take_id
    approve(p, "s01_sh02", k)
    row = {r["id"]: r for r in client.get("/api/films/cottage").json()["shots"]}["s01_sh02"]
    assert row["status"] == "keyframe_approved"
    assert (row["note"], row["needs_you"], row["waiting"]) == (None, False, None)
    run_videos(Project.load(root), FakeBackend(), ["s01_sh02"], log=lambda *a: None)
    row = {r["id"]: r for r in client.get("/api/films/cottage").json()["shots"]}["s01_sh02"]
    assert row["status"] == "video_ready"
    assert (row["needs_you"], row["waiting"]) == (True, "video")
