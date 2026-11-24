from fastapi.testclient import TestClient

from studio.app import create_app

from .conftest import KEY


def test_api_needs_the_key(studio_root):
    c = TestClient(create_app(studio_root, KEY, port=8787), base_url="http://127.0.0.1:8787")
    assert c.get("/api/health").status_code == 401
    r = c.get(f"/api/health?key={KEY}")
    assert r.status_code == 200 and r.json() == {"ok": True}
    assert "studio_key_8787=" in r.headers["set-cookie"] and "HttpOnly" in r.headers["set-cookie"]
    assert "SameSite=strict" in r.headers["set-cookie"].replace("Strict", "strict")
    assert c.get("/api/health").status_code == 200          # cookie now set


def test_wrong_key_and_foreign_host_are_refused(studio_root):
    c = TestClient(create_app(studio_root, KEY, port=8787), base_url="http://127.0.0.1:8787")
    assert c.get("/api/health?key=nope").status_code == 401
    evil = TestClient(create_app(studio_root, KEY, port=8787), base_url="http://evil.example:8787")
    assert evil.get(f"/api/health?key={KEY}").status_code == 403
    local = TestClient(create_app(studio_root, KEY, port=8787), base_url="http://localhost:8787")
    assert local.get(f"/api/health?key={KEY}").status_code == 200


def test_non_ascii_key_is_refused_not_a_crash(studio_root):
    c = TestClient(create_app(studio_root, KEY, port=8787), base_url="http://127.0.0.1:8787")
    assert c.get("/api/health?key=%C3%A9").status_code == 401


def test_spa_is_served_with_fallback(studio_root, tmp_path):
    static = tmp_path / "static"
    (static / "assets").mkdir(parents=True)
    (static / "index.html").write_text("<html>studio</html>")
    (static / "assets" / "app.js").write_text("console.log(1)")
    c = TestClient(create_app(studio_root, KEY, port=8787, static_dir=static), base_url="http://127.0.0.1:8787")
    c.cookies.set("studio_key_8787", KEY)
    assert c.get("/").text == "<html>studio</html>"
    assert c.get("/films/x/shots").text == "<html>studio</html>"     # client route
    assert c.get("/assets/app.js").text == "console.log(1)"
    assert c.get("/api/nope").status_code == 404


def test_cli_refuses_without_a_built_frontend(studio_root, tmp_path, monkeypatch):
    from typer.testing import CliRunner
    from studio import cli
    monkeypatch.setattr(cli, "STATIC_DIR", tmp_path / "missing")
    r = CliRunner().invoke(cli.app, ["--root", str(studio_root), "--no-open"])
    assert r.exit_code == 2 and "reinstall Agentic Cinema Studio" in r.output


def test_python_m_runs_both_clis():
    import subprocess, sys
    for mod in ("filmkit", "storykit"):
        r = subprocess.run([sys.executable, "-m", mod, "--help"], capture_output=True, text=True)
        assert r.returncode == 0 and "Usage" in r.stdout


def test_cookie_is_named_per_port(studio_root):
    c = TestClient(create_app(studio_root, KEY, port=8788), base_url="http://127.0.0.1:8788")
    r = c.get(f"/api/health?key={KEY}")
    assert "studio_key_8788=" in r.headers["set-cookie"]
    other = TestClient(create_app(studio_root, "z" * 64, port=8788), base_url="http://127.0.0.1:8788")
    other.cookies.set("studio_key_8787", KEY)           # another studio's cookie on the same host does not count
    assert other.get("/api/health").status_code == 401


def test_second_studio_on_one_root_is_refused(studio_root, tmp_path, monkeypatch):
    from typer.testing import CliRunner
    from studio import cli
    static = tmp_path / "static"
    static.mkdir()
    (static / "index.html").write_text("x")
    monkeypatch.setattr(cli, "STATIC_DIR", static)
    held = cli._lock_root(studio_root.resolve())
    try:
        r = CliRunner().invoke(cli.app, ["--root", str(studio_root), "--no-open"])
        assert r.exit_code == 2 and "another studio is already running" in r.output
    finally:
        held.close()


def test_no_free_port_says_so(monkeypatch, capsys):
    import socket
    import pytest
    import typer
    from studio import cli

    class Busy:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def bind(self, addr): raise OSError("in use")

    monkeypatch.setattr(socket, "socket", lambda *a, **k: Busy())
    with pytest.raises(typer.Exit):
        cli._free_port(8787)
    assert "no free port" in capsys.readouterr().out
