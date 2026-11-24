import threading

import pytest
import yaml

from filmkit.project import Project
from storykit.project import StoryProject

FILM = {"kind": "film", "title": "The Lighthouse", "name": "the-lighthouse",
        "script": "# The Lighthouse\n\nINT. LAMP ROOM - NIGHT\n\nÉlise climbs. 🌊\n"}
STORY = {"kind": "story", "title": "Transistor", "name": "transistor", "topic": "the invention of the transistor",
         "aspect": "9:16", "minutes": 2.5, "style": "ink", "music": False, "sound": True}


def test_create_film(client, studio_root):
    r = client.post("/api/projects", json=FILM)
    assert r.status_code == 201 and r.json() == {"kind": "film", "name": "the-lighthouse"}
    root = studio_root / "films" / "the-lighthouse"
    assert (root / "script.md").read_text(encoding="utf-8") == FILM["script"]
    p = Project.load(root)
    assert p.film.title == "The Lighthouse" and p.shots == []
    assert [x["name"] for x in client.get("/api/projects").json()] == ["the-lighthouse"]


def test_create_story_topic_and_script(client, studio_root):
    assert client.post("/api/projects", json=STORY).status_code == 201
    s = StoryProject.load(studio_root / "stories" / "transistor")
    assert (s.story.title, s.story.aspect, s.story.minutes, s.story.style) == ("Transistor", "9:16", 2.5, "ink")
    assert s.story.music.enabled is False and s.story.sound.enabled is True
    assert (studio_root / "stories" / "transistor" / "brief.md").read_text().strip() == STORY["topic"]
    body = {k: v for k, v in STORY.items() if k != "topic"} | {"name": "fall", "script": "Once.\r\nTwice.\n"}
    assert client.post("/api/projects", json=body).status_code == 201
    assert (studio_root / "stories" / "fall" / "script.md").read_bytes() == b"Once.\r\nTwice.\n"
    defaults = {"kind": "story", "title": "D", "name": "d", "topic": "x"}
    assert client.post("/api/projects", json=defaults).status_code == 201
    d = StoryProject.load(studio_root / "stories" / "d").story
    assert (d.aspect, d.minutes, d.music.enabled, d.sound.enabled) == ("16:9", 5, True, True)


@pytest.mark.parametrize("patch,keys", [
    ({"title": "   "}, {"title"}),
    ({"title": "x" * 201}, {"title"}),
    ({"name": "../evil"}, {"name"}),
    ({"name": ".hidden"}, {"name"}),
    ({"name": ""}, {"name"}),
    ({"name": "abc\n"}, {"name"}),
    ({"script": "  \n"}, {"script"}),
    ({"extra": 1}, {"extra"}),
])
def test_film_bad_fields(client, patch, keys):
    r = client.post("/api/projects", json=FILM | patch)
    assert r.status_code == 422 and set(r.json()["fields"]) == keys


@pytest.mark.parametrize("patch,keys", [
    ({"script": "x"}, {"source"}),                          # both topic and script
    ({"topic": None}, {"source"}),                          # neither
    ({"topic": "  "}, {"topic"}),
    ({"aspect": "4:3"}, {"aspect"}),
    ({"minutes": 0}, {"minutes"}),
    ({"minutes": 61}, {"minutes"}),
    ({"minutes": "five"}, {"minutes"}),
    ({"music": "yes"}, {"music"}),
])
def test_story_bad_fields(client, patch, keys):
    body = {k: v for k, v in (STORY | patch).items() if v is not None}
    r = client.post("/api/projects", json=body)
    assert r.status_code == 422 and set(r.json()["fields"]) == keys, r.json()


@pytest.mark.parametrize("body", [{}, {"kind": "poem", "title": "x", "name": "x"}, [],
                                  {"kind": []}, {"kind": {"a": 1}}])
def test_bad_kind_is_422(client, body):
    r = client.post("/api/projects", json=body)
    assert r.status_code == 422 and "kind" in r.json()["fields"]


def test_existing_folder_is_409(client, studio_root):
    (studio_root / "films" / "the-lighthouse").mkdir()
    r = client.post("/api/projects", json=FILM)
    assert r.status_code == 409 and r.json()["error"] == "films/the-lighthouse already exists"


def test_dangling_symlink_is_409(client, studio_root):
    (studio_root / "films" / "the-lighthouse").symlink_to(studio_root / "nowhere")
    r = client.post("/api/projects", json=FILM)
    assert r.status_code == 409


def test_creating_the_folder_parent_when_missing(make_client, tmp_path):
    c = make_client(root=tmp_path)
    assert c.post("/api/projects", json=STORY).status_code == 201
    assert (tmp_path / "stories" / "transistor" / "story.yaml").is_file()


def test_racing_creates(client, studio_root):
    codes = []

    def go():
        codes.append(client.post("/api/projects", json=FILM).status_code)

    threads = [threading.Thread(target=go) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(codes) == [201, 409, 409, 409]
    assert [p.name for p in (studio_root / "films").iterdir()] == ["the-lighthouse"]


def test_library_failure_removes_the_temp_folder(client, studio_root, monkeypatch):
    from studio import create
    def boom(*a, **k):
        raise OSError("disk full")
    monkeypatch.setattr(create, "init_project", boom)
    with pytest.raises(OSError):
        client.post("/api/projects", json=FILM)
    assert list((studio_root / "films").iterdir()) == []


def test_create_announces_project_changed(make_client):
    with make_client() as c:
        hub = c.app.state.hub
        seen = []
        real = hub.publish
        hub.publish = lambda kind, data: (seen.append((kind, data)), real(kind, data))
        assert c.post("/api/projects", json=FILM).status_code == 201
        assert ("project_changed", {"kind": "film", "name": "the-lighthouse"}) in seen


NOTES_SCRIPT = "# Cold War\n\n**Frames**\n\n- A spinning globe.\n\nThe war is over.\n"


def test_story_script_with_problems_is_refused_with_the_list(client, studio_root):
    body = {k: v for k, v in STORY.items() if k != "topic"} | {"name": "notes", "script": NOTES_SCRIPT}
    r = client.post("/api/projects", json=body)
    assert r.status_code == 422
    data = r.json()
    assert "script" in data["fields"] and "2 problems" in data["fields"]["script"]
    assert [p["line"] for p in data["script_problems"]] == [3, 5]
    assert data["more"] == 0
    assert not (studio_root / "stories" / "notes").exists()


def test_force_creates_the_story_anyway(client, studio_root):
    body = {k: v for k, v in STORY.items() if k != "topic"} | {"name": "notes", "script": NOTES_SCRIPT, "force": True}
    assert client.post("/api/projects", json=body).status_code == 201
    assert (studio_root / "stories" / "notes" / "script.md").read_text() == NOTES_SCRIPT


def test_the_problem_list_is_capped(client):
    script = "# T\n\n" + "\n".join(f"- item {i}" for i in range(40)) + "\n\nWords.\n"
    body = {k: v for k, v in STORY.items() if k != "topic"} | {"name": "many", "script": script}
    data = client.post("/api/projects", json=body).json()
    # 40 list items, plus the one run-on sentence they join into
    assert len(data["script_problems"]) == 25 and data["more"] == 16
    assert "41 problems" in data["fields"]["script"]


def test_force_must_be_a_boolean_and_topics_and_films_are_not_checked(client, studio_root):
    body = {k: v for k, v in STORY.items() if k != "topic"} | {"name": "x", "script": "Once.", "force": "yes"}
    r = client.post("/api/projects", json=body)
    assert r.status_code == 422 and set(r.json()["fields"]) == {"force"}
    assert client.post("/api/projects", json=STORY | {"topic": "- a bullet topic (0:00–0:15)"}).status_code == 201
    assert client.post("/api/projects", json=FILM | {"script": "- INT. ROOM (0:00–0:15)\n"}).status_code == 201
