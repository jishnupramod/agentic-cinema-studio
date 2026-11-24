import yaml

from filmkit.project import Project

from ..conftest import approve_videos, build_project
from .helpers import snapshot
from .test_views_sound import make_film as sound_film

STALE = {"keyframe": "action or camera changed", "video": "its keyframe is stale"}


def film(studio_root, shots=("s01_sh01",)):
    root = studio_root / "films" / "cottage"
    build_project(root)
    approve_videos(root, list(shots))
    return root


def patch(client, path, set_, expect):
    return client.patch(f"/api/films/cottage/{path}", json={"set": set_, "expect": expect})


def test_patch_shot_returns_detail_and_effects(studio_root, client):
    root = film(studio_root)
    r = patch(client, "shots/s01_sh01", {"action": "Mira waves"}, {"action": "Mira looks out of the window"})
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["changed"] == ["action"] and b["notes"] == []
    assert b["effects"] == ["s01_sh01: keyframe is now stale (action or camera changed)",
                            "s01_sh01: video is now stale (its keyframe is stale)"]
    assert b["detail"]["action"] == "Mira waves" and b["detail"]["stale"] == STALE
    assert Project.load(root).shot("s01_sh01").action == "Mira waves"
    rows = {s["id"]: s for s in client.get("/api/films/cottage").json()["shots"]}
    assert "stale" in rows["s01_sh01"]["flags"] and "stale" not in rows["s02_sh01"]["flags"]
    # back again: fresh
    r = patch(client, "shots/s01_sh01", {"action": "Mira looks out of the window"}, {"action": "Mira waves"})
    assert r.json()["effects"] == ["s01_sh01: keyframe is fresh again", "s01_sh01: video is fresh again"]
    assert r.json()["detail"]["stale"] == {}


def test_patch_conflict_returns_current(studio_root, client):
    film(studio_root)
    r = patch(client, "shots/s01_sh01", {"camera": "close"}, {"camera": "something else"})
    assert r.status_code == 409
    assert r.json() == {"error": "changed on disk since you opened it", "conflict": {"camera": "wide shot"}}


def test_patch_invalid_returns_fields(studio_root, client):
    root = film(studio_root)
    r = patch(client, "shots/s01_sh01", {"duration": 99, "location": "nowhere"},
              {"duration": 1, "location": "lighthouse"})
    assert r.status_code == 422
    assert set(r.json()["fields"]) == {"duration", "location"} and r.json()["error"]
    r = patch(client, "shots/s01_sh01", {"status": "approved"}, {"status": "x"})
    assert r.status_code == 422 and r.json()["fields"] == {"status": "can't be edited"}
    assert client.patch("/api/films/cottage/shots/s01_sh01", json={"set": {}, "expect": {}, "x": 1}).status_code == 422
    assert Project.load(root).shot("s01_sh01").duration == 1


def test_patch_broken_file_409(studio_root, client):
    root = studio_root / "films" / "cottage"
    sound_film(root)
    (root / "sound.yaml").write_text("effects: [unclosed\n")
    r = patch(client, "sound/e01", {"seconds": 3}, {"seconds": 2})
    assert r.status_code == 409 and r.json()["error"].startswith("fix sound.yaml first")
    assert list(r.json()) == ["error"]


def test_patch_unknown_shot_404(studio_root, client):
    film(studio_root)
    assert patch(client, "shots/nope", {"action": "x"}, {"action": "y"}).status_code == 404
    assert client.patch("/api/films/ghost/shots/s01_sh01", json={"set": {}, "expect": {}}).status_code == 404
    assert patch(client, "cast/nobody", {"tokens": "x"}, {"tokens": "y"}).status_code == 404
    assert patch(client, "sound/e99", {"prompt": "x"}, {"prompt": "y"}).status_code == 404


def test_patch_while_job_runs_adds_note(studio_root, make_client):
    film(studio_root)

    class Runner:
        def running_targets(self, kind, name):
            return {"s01_sh01"}

    c = make_client(runner=Runner())
    r = patch(c, "shots/s01_sh01", {"camera": "close"}, {"camera": "wide shot"})
    assert r.status_code == 200
    assert ("a job is working on s01_sh01; anything it makes from the old values will show as stale"
            in r.json()["notes"])


def test_cast_patch_note_matches_the_sheet_job_token(studio_root, make_client):
    """Film sheet jobs target the Cast token, which is "kind:id" when a character and a location share an id;
    voice jobs target the character id."""
    root = film(studio_root)
    loc = root / "bible/locations/mira"
    loc.mkdir(parents=True)
    (loc / "location.yaml").write_text(yaml.safe_dump({"name": "Mira's room", "tokens": "a small attic room"}))

    def note(target):
        return f"a job is working on {target}; anything it makes from the old values will show as stale"

    class Runner:
        targets: set[str] = set()

        def running_targets(self, kind, name):
            return self.targets

    runner = Runner()
    c = make_client(runner=runner)
    runner.targets = {"character:mira"}
    r = patch(c, "cast/character:mira", {"tokens": "Mira, braid"}, {"tokens": "Mira, girl with red scarf"})
    assert r.status_code == 200, r.text
    assert note("character:mira") in r.json()["notes"]
    r = patch(c, "cast/location:mira", {"tokens": "an attic"}, {"tokens": "a small attic room"})
    assert r.status_code == 200, r.text
    assert r.json()["notes"] == []
    runner.targets = {"mira"}                    # a voice job on the character
    r = patch(c, "cast/character:mira", {"tokens": "Mira"}, {"tokens": "Mira, braid"})
    assert note("character:mira") in r.json()["notes"]
    r = patch(c, "cast/location:mira", {"tokens": "an attic room"}, {"tokens": "an attic"})
    assert r.json()["notes"] == []
    runner.targets = {"lighthouse"}
    r = patch(c, "cast/lighthouse", {"tokens": "a lighthouse"}, {"tokens": "inside a stone lighthouse"})
    assert note("lighthouse") in r.json()["notes"]


def test_style_get_and_patch(studio_root, client):
    root = film(studio_root)
    g = client.get("/api/films/cottage/style").json()
    assert [(f["path"], f["label"], f["kind"], f["value"]) for f in g["edit"]] == [
        ("preamble", "Preamble", "textarea", "flat 2D animation, bold outlines"),
        ("negative", "Negative", "textarea", "photo, blurry"),
        ("reminder", "Reminder", "textarea", "2D animation")]
    r = patch(client, "style", {"reminder": "ink"}, {"reminder": "2D animation"})
    assert r.status_code == 200 and r.json()["changed"] == ["reminder"]
    assert r.json()["detail"]["edit"][2]["value"] == "ink"
    assert yaml.safe_load((root / "bible/style/style.yaml").read_text())["reminder"] == "ink"
    assert patch(client, "style", {"reminder": "a"}, {"reminder": "wrong"}).status_code == 409
    assert client.get("/api/films/ghost/style").status_code == 404


def test_cast_patch_character_and_location(studio_root, client):
    root = film(studio_root)
    r = patch(client, "cast/mira", {"tokens": "Mira, red scarf, braid"}, {"tokens": "Mira, girl with red scarf"})
    assert r.status_code == 200, r.text
    assert r.json()["detail"]["id"] == "mira"
    assert [f["value"] for f in r.json()["detail"]["edit"]] == ["", "Mira, red scarf, braid"]
    assert r.json()["effects"]
    r = patch(client, "cast/lighthouse", {"tokens": "a lit lighthouse"}, {"tokens": "inside a stone lighthouse"})
    assert r.status_code == 200 and r.json()["detail"]["edit"][0]["value"] == "a lit lighthouse"
    assert Project.load(root).locations["lighthouse"].tokens == "a lit lighthouse"
    r = patch(client, "cast/lighthouse", {"description": "x"}, {"description": ""})
    assert r.status_code == 422


def test_film_sound_cue_patch(studio_root, client):
    root = studio_root / "films" / "cottage"
    sound_film(root)
    r = patch(client, "sound/e01", {"seconds": 3}, {"seconds": 2})
    assert r.status_code == 200, r.text
    assert r.json()["changed"] == ["seconds"]
    fields = {f["path"]: f for f in r.json()["detail"]["edit"]}
    assert fields["seconds"]["value"] == 3 and (fields["seconds"]["min"], fields["seconds"]["max"]) == (1, 10)
    assert fields["shot"]["options"] == ["s01_sh01", "s01_sh02", "s02_sh01"]
    r = patch(client, "sound/a01", {"last": "s01_sh02"}, {"last": "s02_sh01"})
    assert r.status_code == 200 and r.json()["detail"]["row"]["where"] == "s01_sh01–s01_sh02"
    assert patch(client, "sound/e01", {"shot": "nope"}, {"shot": "s01_sh02"}).status_code == 422


def test_field_specs(studio_root, client):
    film(studio_root)
    d = client.get("/api/films/cottage/shots/s01_sh02").json()
    f = {x["path"]: x for x in d["edit"]}
    assert [x["label"] for x in d["edit"]] == ["Action", "Camera", "Duration (s)", "Dialogue", "Characters",
                                               "Location"]
    assert f["characters"]["kind"] == "multiselect" and f["characters"]["options"] == ["mira", "tom"]
    assert f["location"]["options"] == ["lighthouse"] and f["location"]["nullable"] and f["location"]["value"] is None
    assert (f["duration"]["min"], f["duration"]["max"]) == (0.5, 60)
    assert f["dialogue"]["help"] == "SPEAKER: (delivery) line" and f["dialogue"]["nullable"]
    c = client.get("/api/films/cottage/cast/mira").json()
    assert [x["label"] for x in c["edit"]] == ["Description", "Tokens"]
    assert [x["label"] for x in client.get("/api/films/cottage/cast/lighthouse").json()["edit"]] == ["Tokens"]


def test_edit_views_never_write(studio_root, client):
    root = film(studio_root)
    before = snapshot(studio_root)
    for url in ("/api/films/cottage", "/api/films/cottage/shots/s01_sh01", "/api/films/cottage/style",
                "/api/films/cottage/cast/mira", "/api/films/cottage/cast/lighthouse"):
        assert client.get(url).status_code == 200
    assert snapshot(studio_root) == before
