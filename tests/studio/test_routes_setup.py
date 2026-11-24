"""POST/GET /api/setup/huggingface: sign in with a pasted token, then the licence check. The token never comes back
in any answer; nothing reaches huggingface.co (the conftest blocks it; tests stub login and auth_check)."""
from pathlib import Path

import httpx2
import huggingface_hub
import pytest
from huggingface_hub import constants
from huggingface_hub.errors import GatedRepoError, HfHubHTTPError

from filmkit.settings import config_dir

URL = "https://huggingface.co/api/models/stabilityai/stable-audio-3-small-sfx/auth-check"
SECRET = "hf_secret_route"


def _response(code):
    return httpx2.Response(code, request=httpx2.Request("GET", URL))


@pytest.fixture
def hub(monkeypatch):
    """login saves the token where get_token reads it; auth_check raises `state["error"]` when set."""
    state = {"error": None, "logins": 0}

    def login(token, add_to_git_credential):
        state["logins"] += 1
        if token == "hf_bad":
            raise HfHubHTTPError("401 Client Error: Invalid credentials", response=_response(401))
        Path(constants.HF_TOKEN_PATH).write_text(token)

    def auth_check(repo_id, **kw):
        if state["error"] is not None:
            raise state["error"]
    monkeypatch.setattr(huggingface_hub, "login", login)
    monkeypatch.setattr(huggingface_hub, "auth_check", auth_check)
    return state


def test_hf_route_statuses(client, hub):
    assert client.get("/api/setup/huggingface").json()["status"] == "no_token"
    r = client.post("/api/setup/huggingface", json={})
    assert r.status_code == 200 and r.json() == {"status": "no_token"} and hub["logins"] == 0
    r = client.post("/api/setup/huggingface", json={"token": "hf_bad"})
    assert r.json() == {"status": "bad_token"}
    hub["error"] = GatedRepoError("403 gated", response=_response(403))
    r = client.post("/api/setup/huggingface", json={"token": SECRET})
    assert r.json() == {"status": "licence"} and SECRET not in r.text
    got = client.get("/api/setup/huggingface").json()                # no network: token there, access unknown
    assert got["status"] == "licence" and "stable-audio-3-small-sfx" in got["licence_url"]
    assert SECRET not in str(got)
    hub["error"] = None
    assert client.get("/api/setup/huggingface?check=1").json()["status"] == "ok"
    assert client.get("/api/setup/huggingface").json()["status"] == "ok"
    for f in config_dir().rglob("*"):
        if f.is_file():
            assert SECRET not in f.read_text()


def test_hf_route_clears_the_doctor_cache(client, hub, monkeypatch):
    cleared = []
    cache = client.app.state.doctor_cache
    monkeypatch.setattr(cache, "clear", lambda: cleared.append(1))
    client.post("/api/setup/huggingface", json={"token": SECRET})
    assert cleared


def test_hf_route_unreachable_is_plain(client, hub):
    hub["error"] = httpx2.ConnectError("no route to host")
    r = client.post("/api/setup/huggingface", json={"token": SECRET})
    assert r.status_code == 503 and "Hugging Face" in r.json()["error"] and SECRET not in r.text


def test_hf_route_needs_the_key(make_client, hub):
    c = make_client()
    c.cookies.clear()
    assert c.post("/api/setup/huggingface", json={"token": SECRET}).status_code == 401
    assert c.get("/api/setup/huggingface").status_code == 401
    assert hub["logins"] == 0


def test_hf_route_rejects_a_non_string_token(client, hub):
    r = client.post("/api/setup/huggingface", json={"token": 5})
    assert r.json() == {"status": "no_token"} and hub["logins"] == 0
