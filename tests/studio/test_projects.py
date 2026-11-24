import pytest
import yaml
from PIL import Image

from filmkit.models import TakeRecord
from filmkit.project import Project
from storykit.models import Beat, ImageTake, Line, Storyboard
from storykit.project import StoryProject
from studio.projects import NotFound, ProjectRef, discover, find, summarize

from ..conftest import build_project
from .helpers import snapshot


def make_story(root, title="Tale"):
    root.mkdir(parents=True)
    (root / "story.yaml").write_text(yaml.safe_dump({"title": title}), encoding="utf-8")
    p = StoryProject.load(root)
    p.save_storyboard(Storyboard(script_hash="x", beats=[
        Beat(id="b001", kind="image", picture="a fort", lines=[Line(speaker="narrator", text="Hi.", take="t001")],
             image="i001"),
        Beat(id="b002", kind="image", picture="a river", lines=[Line(speaker="narrator", text="Yo.")]),
    ]))
    folder = p.beat_images_dir("b001")
    folder.mkdir(parents=True)
    Image.new("RGB", (8, 8)).save(folder / "i001.png")
    p.write_record(folder, ImageTake(take_id="i001", beat="b001", file="i001.png", prompt="p", negative="n", seed=1,
                                     template="t", width=8, height=8, inputs_hash="h", created="now"), "i001")
    return root


def approve_keyframe(root):
    p = Project.load(root)
    d = p.take_dir("s01_sh01", "keyframe")
    Image.new("RGB", (8, 8)).save(d / "k001.png")
    p.write_take(TakeRecord(take_id="k001", shot_id="s01_sh01", outcome="ok", file="k001.png"))
    p.update_shot("s01_sh01", lambda s: setattr(s.approved, "keyframe", "k001"))


def test_discovers_films_and_stories(studio_root, client):
    build_project(studio_root / "films" / "cottage")
    build_project(studio_root / "films" / "beach")
    make_story(studio_root / "stories" / "fall", "The Fall")
    (studio_root / "films" / "notes").mkdir()
    build_project(studio_root / "films" / ".hidden")
    approve_keyframe(studio_root / "films" / "cottage")
    rows = client.get("/api/projects").json()
    assert [(r["kind"], r["name"]) for r in rows] == [("film", "beach"), ("film", "cottage"), ("story", "fall")]
    beach, cottage, fall = rows
    assert beach["title"] == "Test Film" and beach["status_line"] == "0/3 shots approved · sound: no sound plan yet" and beach["thumb"] is None
    assert cottage["thumb"] == "/media/film/cottage/takes/s01_sh01/keyframe/k001.png"
    assert fall["title"] == "The Fall"
    assert fall["status_line"] == "1/2 beats with a picture · 1/2 lines voiced"
    assert fall["thumb"] == "/media/story/fall/beats/b001/images/i001.png"
    assert client.get(cottage["thumb"]).status_code == 200 and client.get(fall["thumb"]).status_code == 200


def test_unknown_or_traversing_project_names_are_404(studio_root, client):
    build_project(studio_root / "films" / "cottage")
    build_project(studio_root / "films" / "my film")
    (studio_root / "stories" / "film.yaml").write_text("title: x")
    assert find(studio_root, "film", "my film").name == "my film"
    for kind, name in [("film", "../stories"), ("film", "nope"), ("film", "no such film"), ("story", "cottage"),
                       ("shot", "cottage"), ("film", "")]:
        with pytest.raises(NotFound):
            find(studio_root, kind, name)
    for name in ("..%2Fstories", "nope", "no%20such%20film", "%2e%2e"):
        assert client.get(f"/media/film/{name}/x.png").status_code == 404


def test_broken_project_still_listed(studio_root, client):
    bad = studio_root / "films" / "broken"
    bad.mkdir()
    (bad / "film.yaml").write_text("title: [unclosed")
    (studio_root / "stories" / "bad").mkdir()
    (studio_root / "stories" / "bad" / "story.yaml").write_text("- not a mapping")
    rows = {r["name"]: r for r in client.get("/api/projects").json()}
    for name in ("broken", "bad"):
        assert rows[name]["status_line"].startswith("cannot load: ")
        assert rows[name]["title"] == name and rows[name]["thumb"] is None
    ref = ProjectRef("film", "broken", bad)
    assert summarize(ref).status_line.startswith("cannot load: ")


def test_listing_never_writes_into_projects(studio_root, client):
    cottage = studio_root / "films" / "cottage"
    build_project(cottage)
    approve_keyframe(cottage)
    import shutil
    shutil.rmtree(cottage / "takes" / "s01_sh01" / "keyframe")     # approved take's folder is gone
    for shot in ("s01_sh02", "s02_sh01"):
        shutil.rmtree(cottage / "takes" / shot, ignore_errors=True)
    make_story(studio_root / "stories" / "fall")
    before = snapshot(studio_root)
    rows = client.get("/api/projects").json()
    assert {r["name"] for r in rows} == {"cottage", "fall"}
    assert next(r for r in rows if r["name"] == "cottage")["thumb"] is None
    assert snapshot(studio_root) == before


def test_a_failing_next_step_still_summarizes_the_project(studio_root, monkeypatch):
    import filmkit.stages

    def boom(project):
        raise ValueError("next step broke")

    cottage = build_project(studio_root / "films" / "cottage")
    monkeypatch.setattr(filmkit.stages, "next_step", boom)
    s = summarize(ProjectRef("film", "cottage", cottage))
    assert s.title == "Test Film" and not s.status_line.startswith("cannot load")
    assert s.next == ""
