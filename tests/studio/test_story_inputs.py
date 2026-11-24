import pytest
import yaml

from storykit.project import StoryProject
from studio.story_inputs import BUSY

TOPIC = {"kind": "story", "title": "Transistor", "name": "t", "topic": "the invention of the transistor",
         "aspect": "9:16", "minutes": 2.5, "style": "ink", "music": False, "sound": True}
GOOD = "# The Transistor\n\nA small switch changed the world.\n\nIt began at Bell Labs.\n"
BAD = "# T\n\n- a bullet\n\nWords.\n"


def make(client, studio_root, **over):
    body = TOPIC | over
    if "script" in over:
        body = {k: v for k, v in body.items() if k != "topic"}
    assert client.post("/api/projects", json=body).status_code == 201
    return studio_root / "stories" / body["name"]


def get(client, name="t"):
    r = client.get(f"/api/stories/{name}/inputs")
    assert r.status_code == 200
    return r.json()


def put(client, values: dict, name="t", force=None, version=None):
    cur = get(client, name)
    body = {"values": cur["values"] | values, "version": version or cur["version"]}
    if force is not None:
        body["force"] = force
    return client.put(f"/api/stories/{name}/inputs", json=body)


def test_view_of_a_new_topic_story(client, studio_root):
    make(client, studio_root)
    v = get(client)
    assert v["editable"] is True and v["reason"] is None and isinstance(v["version"], str)
    assert v["values"] == {"title": "Transistor", "source": "topic", "topic": "the invention of the transistor",
                           "script": None, "aspect": "9:16", "minutes": 2.5, "style": "ink",
                           "music": False, "sound": True}


def test_settings_change_keeps_the_rest_of_story_yaml(client, studio_root):
    root = make(client, studio_root)
    data = yaml.safe_load((root / "story.yaml").read_text())
    data["pronounce"] = {"Bell": "bel"}
    (root / "story.yaml").write_text(yaml.safe_dump(data, sort_keys=False))
    r = put(client, {"title": "  The Transistor ", "aspect": "16:9", "minutes": 4, "style": "woodcut",
                     "music": True, "sound": False})
    assert r.status_code == 200, r.json()
    assert r.json()["changed"] == ["title", "aspect", "minutes", "style", "music", "sound"]
    s = StoryProject.load(root).story
    assert (s.title, s.aspect, s.minutes, s.style, s.music.enabled, s.sound.enabled) == \
        ("The Transistor", "16:9", 4, "woodcut", True, False)
    assert s.pronounce == {"Bell": "bel"}
    assert r.json()["detail"]["values"]["title"] == "The Transistor"


def test_nothing_changed_writes_nothing(client, studio_root):
    root = make(client, studio_root)
    before = {p.name: p.stat().st_mtime_ns for p in root.iterdir() if p.is_file() and p.suffix != ".lock"}
    r = put(client, {})
    assert r.status_code == 200 and r.json()["changed"] == [] and r.json()["notes"] == []
    assert {p.name: p.stat().st_mtime_ns for p in root.iterdir() if p.is_file() and p.suffix != ".lock"} == before


def test_topic_to_script_sets_the_brief_aside(client, studio_root):
    root = make(client, studio_root)
    r = put(client, {"source": "script", "script": GOOD})
    assert r.status_code == 200, r.json()
    assert (root / "script.md").read_text() == GOOD and not (root / "brief.md").exists()
    assert (root / "brief.prev.md").read_text().strip() == TOPIC["topic"]
    assert r.json()["changed"] == ["topic", "script"] and "brief.prev.md" in r.json()["notes"][0]
    assert r.json()["detail"]["values"]["source"] == "script"


def test_script_to_topic_sets_the_script_aside(client, studio_root):
    root = make(client, studio_root, script=GOOD)
    r = put(client, {"source": "topic", "topic": "vacuum tubes\n\n"})
    assert r.status_code == 200, r.json()
    assert (root / "brief.md").read_text() == "vacuum tubes\n"
    assert not (root / "script.md").exists() and (root / "script.prev.md").read_text() == GOOD
    assert "run Write" in r.json()["notes"][0]


def test_new_topic_after_write_sets_the_written_script_aside(client, studio_root):
    root = make(client, studio_root)
    (root / "script.md").write_text(GOOD)                       # as if Write ran
    assert get(client)["values"]["script"] == GOOD
    r = put(client, {"topic": "the integrated circuit", "script": GOOD + "\nMore.\n"})   # the topic wins
    assert r.status_code == 200
    assert (root / "brief.md").read_text() == "the integrated circuit\n"
    assert not (root / "script.md").exists() and (root / "script.prev.md").read_text() == GOOD


def test_blanking_the_written_script_sets_it_aside(client, studio_root):
    root = make(client, studio_root)
    (root / "script.md").write_text(GOOD)
    assert put(client, {"script": "  "}).status_code == 200
    assert not (root / "script.md").exists() and (root / "script.prev.md").exists()


def test_editing_the_written_script_is_checked(client, studio_root):
    root = make(client, studio_root)
    (root / "script.md").write_text(GOOD)
    r = put(client, {"script": BAD})
    assert r.status_code == 422 and r.json()["script_problems"][0]["line"] == 3
    assert (root / "script.md").read_text() == GOOD
    assert put(client, {"script": BAD}, force=True).status_code == 200
    assert (root / "script.md").read_text() == BAD and (root / "brief.md").exists()


def test_script_story_check_and_force(client, studio_root):
    root = make(client, studio_root, script=GOOD)
    r = put(client, {"script": BAD, "title": "Changed"})
    assert r.status_code == 422 and set(r.json()["fields"]) == {"script"} and r.json()["more"] == 0
    assert StoryProject.load(root).story.title == "Transistor"             # nothing written
    assert put(client, {"script": BAD}, force=True).status_code == 200
    assert (root / "script.md").read_text() == BAD


def test_unchanged_script_is_not_rewritten_or_checked(client, studio_root):
    root = make(client, studio_root, script=GOOD)
    (root / "script.md").write_bytes(BAD.replace("\n", "\r\n").encode())    # a forced script with CRLF endings
    cur = get(client)
    body = {"values": cur["values"] | {"script": BAD, "title": "New"}, "version": cur["version"]}
    r = client.put("/api/stories/t/inputs", json=body)                     # a text box sends \n
    assert r.status_code == 200 and r.json()["changed"] == ["title"]
    assert (root / "script.md").read_bytes() == BAD.replace("\n", "\r\n").encode()


def test_the_story_pace_sets_the_sentence_limit(client, studio_root):
    root = make(client, studio_root, script=GOOD)
    data = yaml.safe_load((root / "story.yaml").read_text())
    data["pace"] = "dense"                                                  # 18 words, not normal's 30
    (root / "story.yaml").write_text(yaml.safe_dump(data, sort_keys=False))
    long = "# T\n\n" + " ".join(["Word"] + ["word"] * 19) + ".\n"          # 20 words
    r = put(client, {"script": long})
    assert r.status_code == 422 and "dense pace limit of 18" in r.json()["script_problems"][0]["message"]


def test_set_aside_files_are_never_replaced(client, studio_root):
    root = make(client, studio_root)
    assert put(client, {"source": "script", "script": GOOD}).status_code == 200
    assert put(client, {"source": "topic", "topic": "second topic"}).status_code == 200
    r = put(client, {"source": "script", "script": GOOD + "\nMore.\n"})
    assert r.status_code == 200 and "brief.prev.2.md" in r.json()["notes"][0]
    assert (root / "brief.prev.md").read_text().strip() == TOPIC["topic"]
    assert (root / "brief.prev.2.md").read_text() == "second topic\n"
    assert (root / "script.prev.md").read_text() == GOOD


def test_a_missing_script_leaves_the_written_script_alone(client, studio_root):
    root = make(client, studio_root)
    (root / "script.md").write_text(GOOD)
    r = put(client, {"script": None, "minutes": 3})
    assert r.status_code == 200 and r.json()["changed"] == ["minutes"]
    assert (root / "script.md").read_text() == GOOD


def test_a_crlf_brief_is_not_a_topic_change(client, studio_root):
    root = make(client, studio_root, topic="line one\nline two")
    (root / "brief.md").write_bytes(b"line one\r\nline two\r\n")
    (root / "script.md").write_text(GOOD)
    cur = get(client)
    values = cur["values"] | {"topic": "line one\nline two", "title": "X"}
    r = client.put("/api/stories/t/inputs", json={"values": values, "version": cur["version"]})
    assert r.status_code == 200 and r.json()["changed"] == ["title"]
    assert (root / "script.md").read_text() == GOOD


def test_after_the_storyboard_only_some_fields_stay_editable(client, studio_root):
    from studio.story_inputs import BOARDED
    root = make(client, studio_root, script=GOOD)
    (root / "storyboard.yaml").write_text("beats: []\n")
    v = get(client)
    assert v["editable"] is True and v["locked_fields"] == ["aspect", "source", "topic"]
    assert v["lock_reason"] == BOARDED
    r = put(client, {"aspect": "16:9", "title": "X"})
    assert r.status_code == 422 and r.json()["fields"] == {"aspect": "locked: the storyboard exists"}
    assert put(client, {"source": "topic", "topic": "x"}).json()["fields"]["source"] == "locked: the storyboard exists"
    assert put(client, {"script": " "}).json()["fields"] == {"script": "can't be blank once the storyboard exists"}
    r = put(client, {"script": GOOD + "\nMore words here.\n", "style": "woodcut", "title": "New"})
    assert r.status_code == 200, r.json()
    assert r.json()["notes"] == ["Run Storyboard to apply it — unchanged pictures and lines are kept",
                                 "style is part of every picture prompt — all pictures will be redrawn"]
    assert (root / "script.md").read_text().endswith("More words here.\n")


def test_refused_while_a_job_runs(studio_root, make_client):
    class Runner:
        def running_targets(self, kind, name):
            return set()

        def busy(self, kind, name):
            return (kind, name) == ("story", "t")

    c = make_client(runner=Runner())
    make(c, studio_root)
    v = get(c)
    assert v["editable"] is False and v["reason"] == BUSY
    r = c.put("/api/stories/t/inputs", json={"values": v["values"] | {"title": "X"}, "version": v["version"]})
    assert r.status_code == 409 and r.json()["error"] == BUSY


def test_stale_version_is_a_conflict(client, studio_root):
    root = make(client, studio_root)
    cur = get(client)
    (root / "brief.md").write_text("changed elsewhere\n")
    r = client.put("/api/stories/t/inputs", json={"values": cur["values"] | {"title": "X"}, "version": cur["version"]})
    assert r.status_code == 409 and r.json()["conflict"]["topic"] == "changed elsewhere"
    assert StoryProject.load(root).story.title == "Transistor"


@pytest.mark.parametrize("values,keys", [
    ({"title": " "}, {"title"}),
    ({"source": "brief"}, {"source"}),
    ({"source": "script", "script": None}, {"script"}),
    ({"topic": ""}, {"topic"}),
    ({"aspect": "4:3", "minutes": 0}, {"aspect", "minutes"}),
    ({"music": "yes"}, {"music"}),
    ({"extra": 1}, {"extra"}),
])
def test_bad_values(client, studio_root, values, keys):
    make(client, studio_root)
    r = put(client, values)
    assert r.status_code == 422 and set(r.json()["fields"]) == keys


def test_bad_bodies(client, studio_root):
    make(client, studio_root)
    assert client.put("/api/stories/t/inputs", json=[1]).status_code == 422
    r = client.put("/api/stories/t/inputs", json={"values": get(client)["values"], "x": 1})
    assert r.status_code == 422 and set(r.json()["fields"]) == {"version", "x"}
    assert put(client, {}, force="yes").json()["fields"] == {"force": "must be true or false"}
    assert client.get("/api/stories/nope/inputs").status_code == 404
    assert client.put("/api/stories/nope/inputs", json={}).status_code == 404
