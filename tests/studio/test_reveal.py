import os

import pytest

from studio import routes_reveal

from .test_projects import build_project


@pytest.fixture
def opened(monkeypatch):
    calls = []
    monkeypatch.setattr(routes_reveal, "_open", lambda argv: calls.append(argv))
    monkeypatch.setattr(routes_reveal.sys, "platform", "darwin")
    return calls


def film(studio_root):
    root = studio_root / "films" / "cottage"
    build_project(root)
    (root / "export").mkdir()
    (root / "export" / "story.mp4").write_bytes(b"mp4")
    return root


def test_reveals_a_file_and_opens_a_folder(studio_root, client, opened):
    root = film(studio_root)
    r = client.post("/api/films/cottage/reveal", json={"path": "export/story.mp4"})
    assert r.status_code == 200 and r.json() == {"path": str(root.resolve() / "export" / "story.mp4")}
    assert client.post("/api/films/cottage/reveal", json={"path": "export"}).status_code == 200
    assert client.post("/api/films/cottage/reveal", json={"path": ""}).status_code == 200
    assert opened == [["open", "-R", str(root.resolve() / "export" / "story.mp4")],
                      ["open", str(root.resolve() / "export")], ["open", str(root.resolve())]]


def test_reveals_a_story_file(studio_root, client, opened):
    d = studio_root / "stories" / "fall"
    d.mkdir()
    (d / "story.yaml").write_text("title: The Fall\n")
    (d / "export").mkdir()
    r = client.post("/api/stories/fall/reveal", json={"path": "export"})
    assert r.status_code == 200, r.text
    assert opened == [["open", str(d.resolve() / "export")]]


def test_refuses_paths_outside_the_project(studio_root, tmp_path_factory, client, opened):
    root = film(studio_root)
    outside = tmp_path_factory.mktemp("outside")
    (outside / "leak.mp4").write_bytes(b"x")
    os.symlink(outside / "leak.mp4", root / "link.mp4")
    os.symlink(outside, root / "linkdir")
    for rel in ("../../stories", "..", "/etc/passwd", str(outside / "leak.mp4"), "link.mp4", "linkdir",
                "missing.mp4", "export/story.mp4\x00", "~/Desktop"):
        r = client.post("/api/films/cottage/reveal", json={"path": rel})
        assert r.status_code == 404, rel
    assert client.post("/api/films/nobody/reveal", json={"path": "export"}).status_code == 404
    assert client.post("/api/plays/cottage/reveal", json={"path": "export"}).status_code == 404
    assert opened == []


def test_packages_are_revealed_never_opened(studio_root, client, opened):
    root = film(studio_root)
    (root / "Evil.app" / "Contents").mkdir(parents=True)
    (root / "export" / "deck.key").mkdir()
    for rel in ("Evil.app", "export/../Evil.app", "export/deck.key"):
        assert client.post("/api/films/cottage/reveal", json={"path": rel}).status_code == 200
    assert all(argv[:2] == ["open", "-R"] for argv in opened), opened


def test_bad_paths_and_a_failed_open_are_plain_errors(studio_root, client, opened, monkeypatch):
    root = film(studio_root)
    os.symlink(root / "loop", root / "loop")
    for rel in ("loop", "x" * 5000):
        assert client.post("/api/films/cottage/reveal", json={"path": rel}).status_code == 404, rel[:9]

    def boom(argv):
        raise routes_reveal.subprocess.TimeoutExpired(argv, 10)
    monkeypatch.setattr(routes_reveal, "_open", boom)
    r = client.post("/api/films/cottage/reveal", json={"path": "export"})
    assert r.status_code == 500 and r.json()["error"].startswith("Finder didn't open; the file is at ")


def test_needs_the_key(studio_root, make_client, opened):
    film(studio_root)
    c = make_client()
    c.cookies.clear()
    assert c.post("/api/films/cottage/reveal", json={"path": "export"}).status_code == 401
    assert opened == []


def test_only_on_a_mac(studio_root, client, opened, monkeypatch):
    film(studio_root)
    monkeypatch.setattr(routes_reveal.sys, "platform", "linux")
    r = client.post("/api/films/cottage/reveal", json={"path": "export"})
    assert r.status_code == 501 and "macOS" in r.json()["error"] and opened == []
