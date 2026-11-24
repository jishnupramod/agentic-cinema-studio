import yaml

from filmkit.audio.backend import FakeVoiceBackend
from filmkit.audio.sfx import FakeSoundBackend
from filmkit.project import Project
from filmkit.sound import takes as ft
from storykit.models import Beat, Card, Line, Storyboard
from storykit.music import takes as mt
from storykit.music.backend import FakeMusicBackend
from storykit.project import StoryProject
from storykit.sound import takes as st

from ..conftest import approve_videos, build_project
from .helpers import snapshot

FILM_PLAN = {
    "ambience": [{"id": "a01", "first": "s01_sh01", "last": "s02_sh01", "prompt": "sea wind"}],
    "effects": [{"id": "e01", "shot": "s01_sh02", "video": "v009", "at": 0.2, "seconds": 2, "prompt": "door creak"}]}


def make_film(root, plan=FILM_PLAN):
    build_project(root)
    approve_videos(root, ["s01_sh02"])
    (root / "sound.yaml").write_text(yaml.safe_dump(plan, sort_keys=False))
    return Project.load(root)


def test_film_sound_list_states_notes_and_mistimed(studio_root, client):
    root = studio_root / "films" / "cottage"
    p = make_film(root)
    ft.run_sound(p, FakeSoundBackend(), FakeVoiceBackend(), cue_ids=["a01"])
    v = client.get("/api/films/cottage/sound").json()
    assert v["problems"] == [] and v["notes"] == ["1 shots not yet watched — run acs film sound plan"]
    rows = {r["id"]: r for r in v["cues"]}
    assert [r["id"] for r in v["cues"]] == ["a01", "e01"]
    a, e = rows["a01"], rows["e01"]
    assert (a["kind"], a["where"], a["prompt"], a["state"], a["picked"], a["note"]) == (
        "ambience", "s01_sh01–s02_sh01", "sea wind", "fresh", "x001", None)
    assert (e["kind"], e["where"], e["state"], e["picked"]) == ("effect", "s01_sh02", "none", None)
    assert e["note"] == ("e01: timed against v009, s01_sh02 now uses v001 — delete it, or set video: v001 to keep it")


def test_film_cue_exhausted_candidates_need_you(studio_root, client):
    class Talky(FakeVoiceBackend):
        def transcribe(self, wav, language=None):
            return "hello there my friend"
    p = make_film(studio_root / "films" / "cottage")
    ft.run_sound(p, FakeSoundBackend(), Talky(), cue_ids=["e01"])
    rows = {r["id"]: r for r in client.get("/api/films/cottage/sound").json()["cues"]}
    assert rows["e01"]["state"] == "needs_you" and rows["e01"]["picked"] is None


def test_film_cue_detail_takes_and_missing_file(studio_root, client):
    root = studio_root / "films" / "cottage"
    p = make_film(root)
    ft.run_sound(p, FakeSoundBackend(), FakeVoiceBackend(), cue_ids=["e01"])
    (root / "sound" / "e01" / "x002.ready.wav").unlink()
    d = client.get("/api/films/cottage/sound/e01").json()
    assert d["row"]["id"] == "e01"
    t1, t2 = d["takes"]
    assert t1["id"] == "x001" and t1["file"] == "/media/film/cottage/sound/e01/x001.ready.wav"
    assert (t1["picked"], t1["missing"], t1["outcome"], t1["verdict"]) == (True, False, "ok", "pass")
    assert t1["seconds"] and client.get(t1["file"]).status_code == 200
    assert (t2["file"], t2["missing"], t2["picked"]) == (None, True, False)
    assert client.get("/api/films/cottage/sound/e99").status_code == 404


def test_film_broken_plan_is_a_problem_not_a_500(studio_root, client):
    root = studio_root / "films" / "cottage"
    make_film(root)
    (root / "sound.yaml").write_text("ambience: [{id: a01}]\nbogus: 1\n")
    v = client.get("/api/films/cottage/sound").json()
    assert v["cues"] == [] and any("unknown key 'bogus'" in x for x in v["problems"])
    (root / "sound.yaml").write_text(yaml.safe_dump({"effects": [
        {"id": "e01", "shot": "nope", "seconds": 2, "prompt": "x"}]}))
    v = client.get("/api/films/cottage/sound").json()
    assert [c["id"] for c in v["cues"]] == ["e01"] and any("unknown shot nope" in x for x in v["problems"])
    assert client.get("/api/films/cottage/sound/e01").status_code == 200


def test_film_without_a_plan_has_no_cues(studio_root, client):
    build_project(studio_root / "films" / "cottage")
    v = client.get("/api/films/cottage/sound").json()
    assert v == {"cues": [], "notes": [], "problems": []}
    assert client.get("/api/films/cottage/sound/a01").status_code == 404


# --- stories ---------------------------------------------------------------------------------------------------

def make_story(root):
    root.mkdir(parents=True)
    (root / "story.yaml").write_text(yaml.safe_dump({"title": "Tale", "music": {"min_gen_s": 4, "margin_s": 10}}))
    p = StoryProject.load(root)
    p.save_storyboard(Storyboard(script_hash="x", beats=[
        Beat(id="b001", kind="card", card=Card(type="chapter", title="One")),
        Beat(id="b002", kind="image", picture="a fort", lines=[Line(speaker="narrator", text="One.")]),
        Beat(id="b003", kind="card", card=Card(type="chapter", title="Two")),
        Beat(id="b004", kind="image", picture="a river", lines=[Line(speaker="narrator", text="Two.")]),
    ]))
    (root / "sound.yaml").write_text(yaml.safe_dump({
        "ambience": [{"id": "a01", "first": "b002", "last": "b004", "prompt": "wind"}],
        "effects": [{"id": "e01", "beat": "b002", "seconds": 2, "prompt": "clank"}]}, sort_keys=False))
    (root / "music.yaml").write_text(yaml.safe_dump({"cues": [
        {"id": "c01", "chapter": "One", "tags": "calm piano", "bpm": 80, "key": "C major"},
        {"id": "c02", "chapter": "Two", "tags": "strings", "bpm": 70, "key": "A minor"},
        {"id": "c09", "chapter": "Ghost", "tags": "drums", "bpm": 90, "key": "C major"}]}, sort_keys=False))
    return p


def test_story_sound_list_and_cue(studio_root, client):
    root = studio_root / "stories" / "fall"
    p = make_story(root)
    st.run_sound(p, FakeSoundBackend(), FakeVoiceBackend(), cue_ids=["e01"])
    st.approve_sound(p, "e01", "x001")
    (root / "sound" / "e01" / "x002.ready.wav").unlink()
    v = client.get("/api/stories/fall/sound").json()
    assert v["problems"] == [] and v["notes"] == []
    rows = {r["id"]: r for r in v["cues"]}
    assert (rows["a01"]["where"], rows["a01"]["kind"], rows["a01"]["state"]) == ("b002–b004", "ambience", "none")
    assert (rows["e01"]["where"], rows["e01"]["state"], rows["e01"]["picked"]) == ("b002", "fresh", "x001")
    d = client.get("/api/stories/fall/sound/e01").json()
    t1, t2 = d["takes"]
    assert t1["file"] == "/media/story/fall/sound/e01/x001.ready.wav" and t1["picked"]
    assert (t2["file"], t2["missing"]) == (None, True)
    assert client.get("/api/stories/fall/sound/e99").status_code == 404


def test_story_sound_plan_problems(studio_root, client):
    root = studio_root / "stories" / "fall"
    make_story(root)
    (root / "sound.yaml").write_text(yaml.safe_dump({"effects": [
        {"id": "e01", "beat": "b001", "seconds": 2, "prompt": "x"}]}))
    v = client.get("/api/stories/fall/sound").json()
    assert any("is a card" in x for x in v["problems"])
    (root / "sound.yaml").write_text("effects: nope\n")
    v = client.get("/api/stories/fall/sound").json()
    assert v["cues"] == [] and v["problems"]


def test_story_music_list_and_cue(studio_root, client):
    root = studio_root / "stories" / "fall"
    p = make_story(root)
    mt.run_music(p, FakeMusicBackend(), FakeVoiceBackend(), cue_ids=["c01"])
    mt.approve_music(p, "c01", "m001", force=True)
    v = client.get("/api/stories/fall/music").json()
    assert v["problems"] == ["music.yaml: cue c09 has no chapter in the story"]
    rows = {r["id"]: r for r in v["cues"]}
    c1 = rows["c01"]
    assert (c1["kind"], c1["prompt"], c1["picked"]) == ("music", "calm piano, 80 bpm, C major", "m001")
    assert c1["state"] in ("fresh", "needs_you") and c1["where"].startswith("One (")
    assert rows["c02"]["state"] == "none" and rows["c02"]["picked"] is None
    assert rows["c09"]["note"] == "no chapter in the story for this cue" and rows["c09"]["state"] == "none"
    d = client.get("/api/stories/fall/music/c01").json()
    assert d["takes"] and d["takes"][0]["picked"] and d["takes"][0]["seconds"]
    f = d["takes"][0]["file"]
    assert f.startswith("/media/story/fall/music/c01/m001") and client.get(f).status_code == 200
    for bed in (root / "music" / "c01").glob("m001*.bed*.wav"):
        bed.unlink()
    d = client.get("/api/stories/fall/music/c01").json()
    assert d["takes"][0]["missing"] and d["takes"][0]["file"] is None
    assert client.get("/api/stories/fall/music/c77").status_code == 404


def test_story_music_without_a_storyboard(studio_root, client):
    root = studio_root / "stories" / "fall"
    make_story(root)
    (root / "storyboard.yaml").unlink()
    v = client.get("/api/stories/fall/music").json()
    assert v["problems"] == ["no storyboard — run acs story board"]


def test_sound_and_music_gets_never_write(studio_root, client):
    froot = studio_root / "films" / "cottage"
    p = make_film(froot)
    ft.run_sound(p, FakeSoundBackend(), FakeVoiceBackend())
    sroot = studio_root / "stories" / "fall"
    sp = make_story(sroot)
    st.run_sound(sp, FakeSoundBackend(), FakeVoiceBackend())
    mt.run_music(sp, FakeMusicBackend(), FakeVoiceBackend(), cue_ids=["c01"])
    fresh = make_film(studio_root / "films" / "bare", {})          # no takes folders at all
    before = (snapshot(studio_root))
    urls = ["/api/films/cottage/sound", "/api/films/cottage/sound/a01", "/api/films/cottage/sound/e01",
            "/api/films/bare/sound", "/api/stories/fall/sound", "/api/stories/fall/sound/a01",
            "/api/stories/fall/sound/e01", "/api/stories/fall/music", "/api/stories/fall/music/c01",
            "/api/stories/fall/music/c02"]
    for url in urls:
        assert client.get(url).status_code in (200, 404), url
    assert client.get("/api/films/cottage/sound/a01").status_code == 200
    assert client.get("/api/stories/fall/music/c02").status_code == 200
    assert snapshot(studio_root) == before
    assert fresh and not (studio_root / "films" / "bare" / "sound").exists()


def test_running_flag_from_runner(studio_root, make_client):
    make_film(studio_root / "films" / "cottage")
    make_story(studio_root / "stories" / "fall")

    class Runner:
        def running_targets(self, kind, name):
            return {"e01", "c01"} if name in ("cottage", "fall") else set()

    c = make_client(runner=Runner())
    rows = {r["id"]: r["running"] for r in c.get("/api/films/cottage/sound").json()["cues"]}
    assert rows == {"a01": False, "e01": True}
    assert c.get("/api/films/cottage/sound/e01").json()["row"]["running"] is True
    assert c.get("/api/films/cottage/sound/a01").json()["row"]["running"] is False
    rows = {r["id"]: r["running"] for r in c.get("/api/stories/fall/sound").json()["cues"]}
    assert rows == {"a01": False, "e01": True}
    assert c.get("/api/stories/fall/sound/e01").json()["row"]["running"] is True
    rows = {r["id"]: r["running"] for r in c.get("/api/stories/fall/music").json()["cues"]}
    assert rows == {"c01": True, "c02": False, "c09": False}
    assert c.get("/api/stories/fall/music/c01").json()["row"]["running"] is True
    assert c.get("/api/stories/fall/music/c02").json()["row"]["running"] is False


def test_film_cue_detail_has_edit_specs(studio_root, client):
    make_film(studio_root / "films" / "cottage")
    a = {f["path"]: f for f in client.get("/api/films/cottage/sound/a01").json()["edit"]}
    assert list(a) == ["prompt", "first", "last"] and a["first"]["kind"] == "select"
    assert a["last"]["options"] == ["s01_sh01", "s01_sh02", "s02_sh01"] and a["last"]["value"] == "s02_sh01"
    e = {f["path"]: f for f in client.get("/api/films/cottage/sound/e01").json()["edit"]}
    assert list(e) == ["prompt", "shot", "at", "seconds"] and e["at"]["min"] == 0 and e["seconds"]["max"] == 10


def test_story_cue_details_have_edit_specs(studio_root, client):
    make_story(studio_root / "stories" / "fall")
    e = {f["path"]: f for f in client.get("/api/stories/fall/sound/e01").json()["edit"]}
    assert list(e) == ["prompt", "beat", "at", "seconds"] and e["beat"]["options"] == ["b001", "b002", "b003", "b004"]
    assert (e["seconds"]["min"], e["seconds"]["max"]) == (1, 10)
    a = {f["path"]: f for f in client.get("/api/stories/fall/sound/a01").json()["edit"]}
    assert list(a) == ["prompt", "first", "last"] and a["first"]["value"] == "b002"
    m = client.get("/api/stories/fall/music/c01").json()["edit"]
    assert [(f["path"], f["label"], f["value"]) for f in m] == [
        ("tags", "Tags", "calm piano"), ("bpm", "BPM", 80), ("key", "Key", "C major")]
