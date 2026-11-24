import os

from .conftest import KEY
from .test_projects import build_project


def make(studio_root):
    root = studio_root / "films" / "cottage"
    build_project(root)
    (root / "a.wav").write_bytes(bytes(range(250)) * 4)
    return root


def test_serves_a_file_with_range(studio_root, client):
    make(studio_root)
    r = client.get("/media/film/cottage/a.wav", headers={"Range": "bytes=100-199"})
    assert r.status_code == 206 and r.headers["content-range"] == "bytes 100-199/1000"
    assert len(r.content) == 100 and r.content == (bytes(range(250)) * 4)[100:200]
    full = client.get("/media/film/cottage/a.wav")
    assert full.status_code == 200 and len(full.content) == 1000
    assert full.headers["etag"] and full.headers["cache-control"] == "no-cache"
    again = client.get("/media/film/cottage/a.wav", headers={"If-None-Match": full.headers["etag"]})
    assert again.status_code == 304
    suffix = client.get("/media/film/cottage/a.wav", headers={"Range": "bytes=-10"})
    assert suffix.status_code == 206 and len(suffix.content) == 10
    assert client.get("/media/film/cottage/a.wav", headers={"Range": "bytes=2000-"}).status_code == 416
    assert client.get("/media/film/cottage/a.wav", headers={"Range": "bytes=-"}).status_code == 416


def test_refuses_traversal_symlinks_and_bad_extensions(studio_root, tmp_path_factory, client):
    root = make(studio_root)
    outside = tmp_path_factory.mktemp("outside") / "leak.png"
    outside.write_bytes(b"png")
    os.symlink(outside, root / "link.png")
    os.symlink(outside.parent, root / "linkdir")
    (root / "secret.txt").write_text("no")
    for rel in ("..%2Ffilm.yaml", "%2e%2e/%2e%2e/stories/film.yaml", "%2Fetc%2Fpasswd", "link.png",
                "linkdir/leak.png", "secret.txt", "bible", "missing.png", "a.wav%00.png"):
        assert client.get(f"/media/film/cottage/{rel}").status_code == 404, rel
    assert client.get("/media/film/cottage/film.yaml").status_code == 200


def test_media_needs_the_key(studio_root, make_client):
    make(studio_root)
    c = make_client()
    c.cookies.clear()
    assert c.get("/media/film/cottage/a.wav").status_code == 401
    assert c.get(f"/media/film/cottage/a.wav?key={KEY}").status_code == 200


def test_media_url_is_none_outside_the_project(studio_root, tmp_path_factory):
    from studio.media import media_url
    from studio.projects import find
    root = make(studio_root)
    outside = tmp_path_factory.mktemp("outside") / "leak.png"
    outside.write_bytes(b"png")
    os.symlink(outside, root / "link.png")
    ref = find(studio_root, "film", "cottage")
    assert media_url(ref, root / "a.wav") == "/media/film/cottage/a.wav"
    assert media_url(ref, root / ".." / "x.png") is None
    assert media_url(ref, root / "link.png") is None
    assert media_url(ref, outside) is None
