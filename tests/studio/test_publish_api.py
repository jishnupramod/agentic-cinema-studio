import pytest
import yaml
from typer.testing import CliRunner

from storykit.cli import app as storykit_app


@pytest.fixture
def published(studio_root, monkeypatch, client):
    for v in ("FILMKIT_FAKE", "FILMKIT_FAKE_VOICE", "FILMKIT_FAKE_BRAIN"):
        monkeypatch.setenv(v, "1")
    d = studio_root / "stories" / "fall"
    src = studio_root / "src.md"
    src.write_text("# The Fall\n\n## One\n\nThe fortress rose. It cut the strait.\n\n"
                   "## Two\n\nThe river ran red. The siege ended.\n\n## Three\n\nA new city grew.\n")
    r = CliRunner()
    for args in (["new", str(d), "--script", str(src), "--title", "The Fall", "--no-music", "--no-sound"],
                 ["board", "-p", str(d)], ["cast", "--no-sheets", "--count", "1", "-p", str(d)],
                 ["approve", "voice", "narrator", "a001", "-p", str(d)], ["voice", "-p", str(d)],
                 ["images", "-p", str(d)], ["publish", "-p", str(d)]):
        res = r.invoke(storykit_app, args)
        assert res.exit_code == 0, (args, res.output)
    return d


def test_get_publish_view(client, published):
    v = client.get("/api/stories/fall/publish").json()
    assert v["exists"] and v["plan"]["title"] == "The Fall"
    assert v["limits"]["title"] == 100 and v["assembled"]["description"].startswith(v["plan"]["description"])
    assert v["description_length"] == len(v["assembled"]["description"])
    assert v["thumbnails"][0]["image"].startswith("/media/story/fall/export/publish/thumbnail-1.jpg?v=")
    assert v["pictures"] and all(p["url"].startswith("/media/story/fall/beats/") for p in v["pictures"])
    assert v["checklist"] and v["fresh"] is True
    assert all(t["problem"] is None for t in v["thumbnails"])
    assert v["folder"] == "export/publish"
    files = {f["label"]: f for f in v["files"]}
    assert list(files) == ["Video", "Captions", "Title", "Description", "Tags"]
    assert files["Video"]["path"] == "export/story.mp4" and files["Video"]["exists"] is False   # not rendered here
    assert files["Title"] == {"label": "Title", "path": "export/publish/title.txt", "exists": True}
    assert all(f["exists"] for f in v["files"][2:])
    assert any("export/publish/title.txt" in c for c in v["checklist"])


def test_a_thumbnail_whose_beat_is_gone_has_a_problem(client, published):
    path = published / "publish.yaml"
    data = yaml.safe_load(path.read_text())
    data["thumbnails"][0]["beat"] = "b999"
    path.write_text(yaml.safe_dump(data, sort_keys=False))
    v = client.get("/api/stories/fall/publish").json()
    assert v["thumbnails"][0]["problem"] == "thumbnail 1: beat b999 no longer exists — pick another picture"
    assert v["thumbnails"][1]["problem"] is None


def test_get_without_a_kit(client, studio_root):
    (studio_root / "stories" / "empty").mkdir()
    (studio_root / "stories" / "empty" / "story.yaml").write_text("title: Empty\n")
    v = client.get("/api/stories/empty/publish").json()
    assert v["exists"] is False and v["plan"] is None and v["thumbnails"] == []


def test_patch_edits_and_marks_out_of_date(client, published):
    v = client.get("/api/stories/fall/publish").json()
    r = client.patch("/api/stories/fall/publish",
                     json={"set": {"title": "A New Title", "thumbnails.1.hook": "A fresh hook"},
                           "expect": {"title": v["plan"]["title"], "thumbnails.1.hook": v["plan"]["thumbnails"][0]["hook"]}})
    assert r.status_code == 200, r.json()
    body = r.json()
    assert set(body["changed"]) == {"title", "thumbnails.1.hook"}
    assert body["detail"]["plan"]["title"] == "A New Title" and body["detail"]["fresh"] is False


def test_patch_rejects_over_limit_fields(client, published):
    v = client.get("/api/stories/fall/publish").json()
    r = client.patch("/api/stories/fall/publish",
                     json={"set": {"title": "x" * 101}, "expect": {"title": v["plan"]["title"]}})
    assert r.status_code == 422 and "title" in r.json()["fields"]
    r = client.patch("/api/stories/fall/publish", json={"set": {"title": "y"}, "expect": {"title": "stale"}})
    assert r.status_code == 409
    r = client.patch("/api/stories/fall/publish", json={"set": {"drafted_from": "x"}, "expect": {"drafted_from": ""}})
    assert r.status_code == 422


def test_unknown_story_is_404(client, studio_root):
    assert client.get("/api/stories/nope/publish").status_code == 404
