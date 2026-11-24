import json

import yaml
from PIL import Image

from filmkit import sheets as sh
from filmkit.audio.backend import FakeVoiceBackend
from filmkit.audio.sfx import FakeSoundBackend
from filmkit.audio.takes import DialogueTake, write_dialogue_take
from filmkit.audio.voices import VoiceSpec, load_voice, load_voice_at, save_voice, voice_hash
from filmkit.backends.fake import FakeBackend
from filmkit.pipeline import run_keyframes, run_videos
from filmkit.project import Project
from filmkit.sound import takes as ft
from storykit.models import Beat, Line, Storyboard
from storykit.music import takes as mt
from storykit.music.backend import FakeMusicBackend
from storykit.project import StoryProject
from storykit.sound import takes as st

from ..conftest import build_project
from .test_views_cast import MIRA, audition, make_film as cast_film, make_story as cast_story, sheet, story_audition, story_sheet
from .test_views_sound import FILM_PLAN, make_film as sound_film, make_story as sound_story
from .test_views_story import image_take, line_take, make_story as story_with_board

QUIET = lambda *a: None  # noqa: E731


def film(root):
    build_project(root)
    return Project.load(root)


def make_keyframes(root, shots):
    p = Project.load(root)
    run_keyframes(p, FakeBackend(), shots, log=QUIET)
    return Project.load(root)


def fail_verdict(path):
    data = yaml.safe_load(path.read_text())          # JSON is valid YAML
    data["verdict"], data["reasons"] = "fail", ["too noisy"]
    path.write_text(json.dumps(data) if path.suffix == ".json" else yaml.safe_dump(data))


# --- film shots -----------------------------------------------------------------------------------------------

def test_approve_keyframe_then_video(studio_root, client):
    root = studio_root / "films" / "cottage"
    film(root)
    p = make_keyframes(root, ["s01_sh02"])
    kid = p.list_takes("s01_sh02", "keyframe")[0].take_id
    r = client.post("/api/films/cottage/approve", json={"kind": "keyframe", "shot": "s01_sh02", "take": kid})
    assert r.status_code == 200 and r.json()["notes"] == []
    assert r.json()["detail"]["approved"]["keyframe"] == kid
    assert Project.load(root).shot("s01_sh02").approved.keyframe == kid
    run_videos(Project.load(root), FakeBackend(), ["s01_sh02"], log=QUIET)
    vid = Project.load(root).list_takes("s01_sh02", "video")[0].take_id
    r = client.post("/api/films/cottage/approve", json={"kind": "video", "shot": "s01_sh02", "take": vid})
    assert r.status_code == 200
    assert Project.load(root).shot("s01_sh02").approved.video == vid
    assert r.json()["detail"]["approved"]["video"] == vid


def test_approve_returns_view_read_after_the_write(studio_root, client):
    root = studio_root / "films" / "cottage"
    film(root)
    p = make_keyframes(root, ["s01_sh02"])
    kid = p.list_takes("s01_sh02", "keyframe")[0].take_id
    before = client.get("/api/films/cottage/shots/s01_sh02").json()
    assert before["approved"]["keyframe"] is None
    d = client.post("/api/films/cottage/approve",
                    json={"kind": "keyframe", "shot": "s01_sh02", "take": kid}).json()["detail"]
    assert d["approved"]["keyframe"] == kid
    assert [k["approved"] for k in d["keyframes"] if k["id"] == kid] == [True]
    assert client.get("/api/films/cottage/shots/s01_sh02").json()["approved"]["keyframe"] == kid


def test_approve_refusals_and_unknowns(studio_root, client):
    root = studio_root / "films" / "cottage"
    film(root)
    make_keyframes(root, ["s01_sh02"])
    r = client.post("/api/films/cottage/approve", json={"kind": "keyframe", "shot": "s01_sh02", "take": "k999"})
    assert r.status_code == 409 and r.json()["can_force"] is False and "k999" in r.json()["error"]
    r = client.post("/api/films/cottage/approve", json={"kind": "video", "shot": "s01_sh02", "take": "v001"})
    assert r.status_code == 409 and r.json()["can_force"] is False
    assert client.post("/api/films/cottage/approve",
                       json={"kind": "keyframe", "shot": "nope", "take": "k001"}).status_code == 404
    assert client.post("/api/films/ghost/approve",
                       json={"kind": "keyframe", "shot": "s01_sh02", "take": "k001"}).status_code == 404
    assert client.post("/api/films/cottage/approve",
                       json={"kind": "keyframe", "shot": "s01_sh02", "take": "k001", "x": 1}).status_code == 422
    assert client.post("/api/films/cottage/approve",
                       json={"kind": "audio", "shot": "s01_sh02", "take": "k001"}).status_code == 422


def test_approve_dialogue_notes(studio_root, client):
    root = studio_root / "films" / "cottage"
    film(root)
    shots = yaml.safe_load((root / "shots.yaml").read_text())
    shots[0]["dialogue"] = "MIRA: Hello there."
    (root / "shots.yaml").write_text(yaml.safe_dump(shots, sort_keys=False))
    save_voice(root, "mira", VoiceSpec(instruct="female, young", seed=7, ref_text="Hello there.", approved="a001"))
    ref = root / "bible/characters/mira/voice/reference.wav"
    ref.parent.mkdir(parents=True, exist_ok=True)
    ref.write_bytes(b"reference-audio")
    write_dialogue_take(root, DialogueTake(
        take_id="d001", shot_id="s01_sh01", outcome="ok", speaker="mira", text="Hello there.", engine="omnivoice",
        voice_hash=voice_hash(root, "mira"), file="d001.wav", duration=2.13, verdict="pass"))
    r = client.post("/api/films/cottage/approve", json={"kind": "dialogue", "shot": "s01_sh01", "take": "d001"})
    assert r.status_code == 200, r.text
    assert r.json()["notes"] == ["shot duration set to 2.4375 s"]
    assert r.json()["detail"]["approved"]["dialogue"] == "d001" and r.json()["detail"]["duration"] == 2.4375
    assert Project.load(root).shot("s01_sh01").approved.dialogue == "d001"
    r = client.post("/api/films/cottage/approve", json={"kind": "dialogue", "shot": "s01_sh01", "take": "d404"})
    assert r.status_code == 409 and r.json()["can_force"] is False


# --- film cast ------------------------------------------------------------------------------------------------

def test_approve_film_sheet_lists_stale_shots(studio_root, client):
    root = studio_root / "films" / "cottage"
    p = cast_film(root)
    sheet(p, MIRA, "s001")
    make_keyframes(root, ["s01_sh01"])            # keyframe drawn before the sheet is approved
    r = client.post("/api/films/cottage/cast/mira/approve", json={"what": "sheet", "take": "s001"})
    assert r.status_code == 200, r.text
    assert r.json()["detail"]["sheets"][0]["approved"] is True
    assert r.json()["notes"] == ["s01_sh01 has keyframes drawn before this sheet — redo them if they no longer match"]
    assert sh.read_approval(Project.load(root), MIRA).take_id == "s001"
    r = client.post("/api/films/cottage/cast/mira/approve", json={"what": "sheet", "take": "s404"})
    assert r.status_code == 409 and r.json()["can_force"] is False
    assert client.post("/api/films/cottage/cast/nobody/approve",
                       json={"what": "sheet", "take": "s001"}).status_code == 404


def test_film_voice_failed_check_needs_force(studio_root, client):
    root = studio_root / "films" / "cottage"
    cast_film(root)
    save_voice(root, "mira", VoiceSpec(description="soft", instruct="warm"))
    audition(root, "mira", "a001")
    p = root / "bible/characters/mira/voice/auditions/a001.json"
    fail_verdict(p)
    r = client.post("/api/films/cottage/cast/mira/approve", json={"what": "voice", "take": "a001"})
    assert r.status_code == 409 and r.json()["can_force"] is True
    assert load_voice(root, "mira").approved is None
    r = client.post("/api/films/cottage/cast/mira/approve", json={"what": "voice", "take": "a001", "force": True})
    assert r.status_code == 200 and r.json()["detail"]["voice"]["approved"] == "a001"
    assert load_voice(root, "mira").approved == "a001"
    r = client.post("/api/films/cottage/cast/mira/approve", json={"what": "voice", "take": "a999"})
    assert r.status_code == 409 and r.json()["can_force"] is False


def test_film_voice_that_drops_words_needs_approve_anyway(studio_root, client):
    root = studio_root / "films" / "cottage"
    cast_film(root)
    save_voice(root, "mira", VoiceSpec(description="soft", instruct="warm"))
    audition(root, "mira", "a001", transcript="Hello.")      # "Hello there." heard as "Hello."
    detail = client.get("/api/films/cottage/cast/mira").json()
    [a] = detail["voice"]["auditions"]
    assert a["verdict"] == "fail" and a["reasons"] == ['words differ from the text: dropped "there"']
    r = client.post("/api/films/cottage/cast/mira/approve", json={"what": "voice", "take": "a001"})
    assert r.status_code == 409 and r.json()["can_force"] is True
    assert load_voice(root, "mira").approved is None
    r = client.post("/api/films/cottage/cast/mira/approve", json={"what": "voice", "take": "a001", "force": True})
    assert r.status_code == 200 and load_voice(root, "mira").approved == "a001"


# --- film sound -----------------------------------------------------------------------------------------------

def test_film_sound_pick_and_force(studio_root, client):
    root = studio_root / "films" / "cottage"
    p = sound_film(root)
    ft.run_sound(p, FakeSoundBackend(), FakeVoiceBackend(), cue_ids=["e01"])
    fail_verdict(root / "sound" / "e01" / "x002.yaml")
    r = client.post("/api/films/cottage/sound/e01/pick", json={"take": "x002"})
    assert r.status_code == 409 and r.json()["can_force"] is True
    r = client.post("/api/films/cottage/sound/e01/pick", json={"take": "x002", "force": True})
    assert r.status_code == 200 and r.json()["notes"] == []
    assert [t["picked"] for t in r.json()["detail"]["takes"]] == [False, True]
    r = client.post("/api/films/cottage/sound/e01/pick", json={"take": "x404"})
    assert r.status_code == 409 and r.json()["can_force"] is False
    assert client.post("/api/films/cottage/sound/e99/pick", json={"take": "x001"}).status_code == 404


# --- stories --------------------------------------------------------------------------------------------------

def test_story_pick_image_and_line(studio_root, client):
    p = story_with_board(studio_root / "stories" / "tale")
    image_take(p, "b002", "i003")
    line_take(p, "b002", 1, "t002")
    r = client.post("/api/stories/tale/pick", json={"what": "image", "beat": "b002", "take": "i003"})
    assert r.status_code == 200 and "notes" not in r.json()
    assert r.json()["detail"]["image_takes"][2]["picked"] is True
    assert StoryProject.load(p.root).storyboard().beats[1].image == "i003"
    r = client.post("/api/stories/tale/pick", json={"what": "line", "beat": "b002", "line": 1, "take": "t002"})
    assert r.status_code == 200 and r.json()["detail"]["lines"][0]["picked"] == "t002"
    assert StoryProject.load(p.root).storyboard().beats[1].lines[0].take == "t002"


def test_story_pick_refusals(studio_root, client):
    story_with_board(studio_root / "stories" / "tale")
    bad_line = client.post("/api/stories/tale/pick", json={"what": "line", "beat": "b002", "line": 9, "take": "t001"})
    assert bad_line.status_code == 409 and bad_line.json()["can_force"] is False
    assert client.post("/api/stories/tale/pick",
                       json={"what": "line", "beat": "b002", "take": "t001"}).status_code == 409
    assert client.post("/api/stories/tale/pick",
                       json={"what": "image", "beat": "b002", "take": "i404"}).status_code == 409
    assert client.post("/api/stories/tale/pick",
                       json={"what": "image", "beat": "b404", "take": "i001"}).status_code == 404


def test_story_cast_sheet_and_voice(studio_root, client):
    p = cast_story(studio_root / "stories" / "tale")
    story_sheet(p, "tom", "s001")
    r = client.post("/api/stories/tale/cast/tom/approve", json={"what": "sheet", "take": "s001"})
    assert r.status_code == 200 and r.json()["detail"]["sheets"][0]["approved"] is True
    assert StoryProject.load(p.root).cast()["tom"].sheet == "s001"
    assert client.post("/api/stories/tale/cast/tom/approve",
                       json={"what": "sheet", "take": "s9"}).status_code == 409
    story_audition(p, "tom", "a001")                 # a failed check (story_audition makes a failing one)
    r = client.post("/api/stories/tale/cast/tom/approve", json={"what": "voice", "take": "a001"})
    assert r.status_code == 409 and r.json()["can_force"] is True
    r = client.post("/api/stories/tale/cast/tom/approve", json={"what": "voice", "take": "a001", "force": True})
    assert r.status_code == 200 and r.json()["detail"]["voice"]["approved"] == "a001"
    assert load_voice_at(StoryProject.load(p.root).voice_dir("tom")).approved == "a001"
    r = client.post("/api/stories/tale/cast/fort/approve", json={"what": "voice", "take": "a001"})
    assert r.status_code == 409 and r.json()["can_force"] is False
    assert client.post("/api/stories/tale/cast/nobody/approve",
                       json={"what": "sheet", "take": "s001"}).status_code == 404


def test_story_sound_and_music_picks(studio_root, client):
    root = studio_root / "stories" / "fall"
    p = sound_story(root)
    st.run_sound(p, FakeSoundBackend(), FakeVoiceBackend(), cue_ids=["e01"])
    fail_verdict(root / "sound" / "e01" / "x002.yaml")
    r = client.post("/api/stories/fall/sound/e01/pick", json={"take": "x002"})
    assert r.status_code == 409 and r.json()["can_force"] is True
    r = client.post("/api/stories/fall/sound/e01/pick", json={"take": "x002", "force": True})
    assert r.status_code == 200 and r.json()["detail"]["takes"][1]["picked"] is True
    assert client.post("/api/stories/fall/sound/e01/pick", json={"take": "x404"}).json()["can_force"] is False
    assert client.post("/api/stories/fall/sound/e99/pick", json={"take": "x001"}).status_code == 404

    mt.run_music(p, FakeMusicBackend(), FakeVoiceBackend(), cue_ids=["c01"])
    takes = sorted((root / "music" / "c01").glob("*.yaml"))
    assert takes
    tid = takes[-1].stem
    fail_verdict(takes[-1])
    r = client.post("/api/stories/fall/music/c01/pick", json={"take": tid})
    assert r.status_code == 409 and r.json()["can_force"] is True
    r = client.post("/api/stories/fall/music/c01/pick", json={"take": tid, "force": True})
    assert r.status_code == 200 and any(t["picked"] for t in r.json()["detail"]["takes"])
    assert client.post("/api/stories/fall/music/c01/pick", json={"take": "m404"}).json()["can_force"] is False
    assert client.post("/api/stories/fall/music/c99/pick", json={"take": tid}).status_code == 404


def test_pick_responses_carry_the_running_mark(studio_root, make_client):
    root = studio_root / "films" / "cottage"
    p = sound_film(root)
    ft.run_sound(p, FakeSoundBackend(), FakeVoiceBackend(), cue_ids=["e01"])

    class Runner:
        def running_targets(self, kind, name):
            return {"e01"}

    r = make_client(runner=Runner()).post("/api/films/cottage/sound/e01/pick", json={"take": "x001"})
    assert r.status_code == 200 and r.json()["detail"]["row"]["running"] is True


# --- broken projects ------------------------------------------------------------------------------------------

def test_broken_projects_are_409_not_500(studio_root, client):
    film(studio_root / "films" / "bad")
    (studio_root / "films" / "bad" / "shots.yaml").write_text("- id: [unclosed\n")
    r = client.get("/api/films/bad")
    assert r.status_code == 409 and r.json()["error"] and r.json()["can_force"] is False
    story_with_board(studio_root / "stories" / "badtale")
    (studio_root / "stories" / "badtale" / "story.yaml").write_text("title: [unclosed\n")
    r = client.get("/api/stories/badtale")
    assert r.status_code == 409 and r.json()["error"] and r.json()["can_force"] is False
    assert client.get("/api/films/bad/shots/nope").status_code in (404, 409)
    film(studio_root / "films" / "ok")
    assert client.get("/api/films/ok/shots/nope").status_code == 404
