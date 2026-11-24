import yaml
from filmkit.audio.voices import VoiceSpec, save_voice_at
from storykit.images import current_image_hash
from storykit.models import CastEntry
from storykit.project import StoryProject
from storykit.voice import current_line_hash

from .helpers import snapshot
from .test_views_sound import make_story as sound_story
from .test_views_story import image_take, line_take


def story(studio_root, name="fall"):
    root = studio_root / "stories" / name
    p = sound_story(root)
    p.write_cast_if_absent("narrator", CastEntry(kind="voice", name="Narrator"))
    p.write_cast_if_absent("tom", CastEntry(kind="character", name="Old Tom", description="a grey sailor"))
    p.write_cast_if_absent("fort", CastEntry(kind="place", name="The Fort", description="stone walls"))
    save_voice_at(p.voice_dir("narrator"), VoiceSpec(description="calm", instruct="calm", approved="a001"))
    return root


def approve(root):
    """b002: a picked image and a picked first line, both fresh."""
    p = StoryProject.load(root)
    beat = p.storyboard().beats[1]
    image_take(p, "b002", "i001", inputs_hash=current_image_hash(p, beat))
    line_take(p, "b002", 1, "t001", inputs_hash=current_line_hash(p, beat, 1))

    def pick(b):
        b.image = "i001"
        b.lines[0].take = "t001"
    p.update_beat("b002", pick)
    return p


def patch(client, path, set_, expect):
    return client.patch(f"/api/stories/fall/{path}", json={"set": set_, "expect": expect})


def test_patch_beat_line_text_effects(studio_root, client):
    root = story(studio_root)
    approve(root)
    rows = {r["id"]: r for r in client.get("/api/stories/fall").json()["beats"]}
    assert "stale" not in rows["b002"]["flags"]
    r = patch(client, "beats/b002", {"lines.1.text": "Uno."}, {"lines.1.text": "One."})
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["changed"] == ["lines.1.text"]
    assert len(b["effects"]) == 1 and b["effects"][0].startswith("b002: line 1 is now stale")
    d = b["detail"]
    assert d["lines"][0]["text"] == "Uno." and d["lines"][0]["stale"] is True and d["image_stale"] is False
    assert StoryProject.load(root).storyboard().beats[1].lines[0].text == "Uno."
    rows = {r["id"]: r for r in client.get("/api/stories/fall").json()["beats"]}
    assert "stale" in rows["b002"]["flags"] and "stale" not in rows["b003"]["flags"]
    r = patch(client, "beats/b002", {"picture": "a harbour"}, {"picture": "a fort"})
    assert r.json()["detail"]["image_stale"] is True and r.json()["effects"][0].startswith("b002: image is now stale")


def test_patch_settings_pronounce(studio_root, client):
    root = story(studio_root)
    g = client.get("/api/stories/fall/settings").json()
    assert [(f["path"], f["label"], f["kind"]) for f in g["edit"]] == [
        ("style", "Style", "textarea"), ("negative", "Negative", "textarea"),
        ("pronounce", "Pronunciations", "map")]
    assert g["edit"][2]["value"] == {} and g["edit"][2]["help"] == "word → how to say it"
    r = patch(client, "settings", {"pronounce": {"Kyiv": "keev"}}, {"pronounce": {}})
    assert r.status_code == 200, r.text
    assert r.json()["changed"] == ["pronounce"]
    assert r.json()["detail"]["edit"][2]["value"] == {"Kyiv": "keev"}
    assert yaml.safe_load((root / "story.yaml").read_text())["pronounce"] == {"Kyiv": "keev"}
    assert patch(client, "settings", {"pronounce": {"a": ""}}, {"pronounce": {"Kyiv": "keev"}}).status_code == 422
    assert patch(client, "settings", {"style": "ink"}, {"style": "wrong"}).status_code == 409
    assert client.get("/api/stories/ghost/settings").status_code == 404


def test_patch_music_cue_invalid_key_422(studio_root, client):
    root = story(studio_root)
    before = (root / "music.yaml").read_text()
    r = patch(client, "music/c01", {"key": "H major"}, {"key": "C major"})
    assert r.status_code == 422 and "key" in r.json()["fields"]
    assert (root / "music.yaml").read_text() == before
    r = patch(client, "music/c01", {"bpm": 90}, {"bpm": 80})
    assert r.status_code == 200, r.text
    f = {x["path"]: x for x in r.json()["detail"]["edit"]}
    assert f["bpm"]["value"] == 90 and (f["bpm"]["min"], f["bpm"]["max"]) == (40, 200)
    assert f["key"]["kind"] == "select" and "C major" in f["key"]["options"] and f["tags"]["kind"] == "textarea"


def test_patch_story_sound_cue(studio_root, client):
    story(studio_root)
    r = patch(client, "sound/e01", {"seconds": 3, "beat": "b004"}, {"seconds": 2, "beat": "b002"})
    assert r.status_code == 200, r.text
    d = r.json()["detail"]
    assert d["row"]["where"] == "b004"
    f = {x["path"]: x for x in d["edit"]}
    assert f["seconds"]["value"] == 3 and f["beat"]["options"] == ["b001", "b002", "b003", "b004"]
    r = patch(client, "sound/a01", {"last": "b003"}, {"last": "b004"})
    assert r.status_code == 200 and r.json()["detail"]["row"]["where"] == "b002–b003"
    assert patch(client, "sound/e01", {"beat": "b999"}, {"beat": "b004"}).status_code == 422


def test_patch_cast_name(studio_root, client):
    root = story(studio_root)
    r = patch(client, "cast/tom", {"name": "Young Tom"}, {"name": "Old Tom"})
    assert r.status_code == 200, r.text
    assert r.json()["changed"] == ["name"] and r.json()["detail"]["name"] == "Young Tom"
    assert [(f["path"], f["value"]) for f in r.json()["detail"]["edit"]] == [
        ("name", "Young Tom"), ("description", "a grey sailor")]
    assert StoryProject.load(root).cast()["tom"].name == "Young Tom"
    assert patch(client, "cast/tom", {"name": ""}, {"name": "Young Tom"}).status_code == 422
    assert patch(client, "cast/tom", {"name": "x"}, {"name": "nope"}).status_code == 409


def test_patch_unknown_beat_404(studio_root, client):
    story(studio_root)
    assert patch(client, "beats/b999", {"picture": "x"}, {"picture": "y"}).status_code == 404
    assert client.patch("/api/stories/ghost/beats/b002", json={"set": {}, "expect": {}}).status_code == 404
    assert patch(client, "cast/nobody", {"name": "x"}, {"name": "y"}).status_code == 404
    assert patch(client, "music/c77", {"bpm": 90}, {"bpm": 80}).status_code == 404
    assert patch(client, "sound/e99", {"seconds": 3}, {"seconds": 2}).status_code == 404


def test_patch_broken_plans_409(studio_root, client):
    root = story(studio_root)
    (root / "music.yaml").write_text("cues: [unclosed\n")
    (root / "sound.yaml").write_text("effects: [unclosed\n")
    r = patch(client, "music/c01", {"bpm": 90}, {"bpm": 80})
    assert r.status_code == 409 and r.json()["error"].startswith("fix music.yaml first")
    r = patch(client, "sound/e01", {"seconds": 3}, {"seconds": 2})
    assert r.status_code == 409 and r.json()["error"].startswith("fix sound.yaml first")


def test_patch_while_job_runs_adds_note(studio_root, make_client):
    story(studio_root)

    class Runner:
        def running_targets(self, kind, name):
            return {"b002", "c01", "e01", "tom"}

    c = make_client(runner=Runner())
    note = "a job is working on {}; anything it makes from the old values will show as stale"
    r = patch(c, "beats/b002", {"overlay": "Fort"}, {"overlay": None})
    assert r.status_code == 200 and note.format("b002") in r.json()["notes"]
    assert note.format("c01") in patch(c, "music/c01", {"bpm": 90}, {"bpm": 80}).json()["notes"]
    r = patch(c, "sound/e01", {"seconds": 3}, {"seconds": 2})
    assert note.format("e01") in r.json()["notes"] and r.json()["detail"]["row"]["running"] is True
    assert note.format("tom") in patch(c, "cast/tom", {"description": "x"}, {"description": "a grey sailor"}).json()["notes"]


def test_beat_field_specs(studio_root, client):
    story(studio_root)
    d = client.get("/api/stories/fall/beats/b002").json()
    f = {x["path"]: x for x in d["edit"]}
    assert [x["label"] for x in d["edit"]] == ["Picture", "Cast", "Move", "Overlay", "Line 1 speaker", "Line 1 text"]
    assert f["cast"]["kind"] == "multiselect" and f["cast"]["options"] == ["fort", "narrator", "tom"]
    assert f["cast"]["help"] == "up to 3" and f["cast"]["max"] == 3
    assert f["move"]["kind"] == "select" and "push_in" in f["move"]["options"] and f["move"]["value"] == "push_in"
    assert f["overlay"]["nullable"] and f["overlay"]["value"] is None
    assert f["lines.1.speaker"]["options"] == ["narrator", "tom"] and f["lines.1.speaker"]["value"] == "narrator"
    assert f["lines.1.text"]["kind"] == "textarea"
    card = client.get("/api/stories/fall/beats/b001").json()
    assert [(x["path"], x["label"], x["kind"], x["value"]) for x in card["edit"]] == [
        ("card.title", "Title", "text", "One"), ("card.subtitle", "Subtitle", "text", ""),
        ("card.heading", "Heading", "text", ""), ("card.body", "Body", "textarea", "")]
    assert card["image_stale"] is False


def test_hold_only_without_lines(studio_root, client):
    root = story(studio_root)
    p = StoryProject.load(root)

    def drop(b):
        b.lines = []
        b.hold = 3.0
    p.update_beat("b002", drop)
    f = {x["path"]: x for x in client.get("/api/stories/fall/beats/b002").json()["edit"]}
    assert "hold" in f and f["hold"]["min"] == 0.5 and f["hold"]["kind"] == "number" and "lines.1.text" not in f


def test_story_edit_views_never_write(studio_root, client):
    root = story(studio_root)
    approve(root)
    before = snapshot(studio_root)
    for url in ("/api/stories/fall", "/api/stories/fall/beats/b002", "/api/stories/fall/beats/b001",
                "/api/stories/fall/settings", "/api/stories/fall/cast/tom", "/api/stories/fall/music/c01",
                "/api/stories/fall/sound/e01"):
        assert client.get(url).status_code == 200, url
    assert snapshot(studio_root) == before
