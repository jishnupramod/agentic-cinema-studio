"""Hugging Face sign-in for Stable Audio: the token check, the local readiness answer, and `acs setup huggingface`.
The conftest points huggingface_hub's token and cache at a temp folder; nothing here reaches the network."""
import logging
from pathlib import Path

import httpx2
import huggingface_hub
import pytest
import yaml
from huggingface_hub import constants
from huggingface_hub.errors import GatedRepoError, HfHubHTTPError
from typer.testing import CliRunner

from filmkit import hf
from filmkit.cli import app
from filmkit.settings import config_dir

runner = CliRunner()
URL = "https://huggingface.co/api/models/stabilityai/stable-audio-3-small-sfx/auth-check"


def _response(code: int) -> httpx2.Response:
    return httpx2.Response(code, request=httpx2.Request("GET", URL))


def _signed_in(token: str = "hf_test") -> None:
    Path(constants.HF_TOKEN_PATH).write_text(token)


def _installed(tmp_path: Path) -> Path:
    exe = tmp_path / "sa3" / ".venv" / "bin" / "stable-audio"
    exe.parent.mkdir(parents=True)
    exe.write_text("#!/bin/sh\n")
    return tmp_path / "sa3"


@pytest.fixture
def no_fake(monkeypatch):
    for prefix in ("ACS_", "FILMKIT_", "STORYKIT_"):
        for name in ("FAKE", "FAKE_SOUND"):
            monkeypatch.delenv(prefix + name, raising=False)


def _auth(monkeypatch, outcome):
    calls = []

    def fake(repo_id, **kw):
        calls.append((repo_id, kw))
        if outcome is not None:
            raise outcome
    monkeypatch.setattr(huggingface_hub, "auth_check", fake)
    return calls


def test_check_access_maps_errors(monkeypatch):
    assert hf.check_access() == "no_token"            # no token: no network call at all
    _signed_in()
    _auth(monkeypatch, GatedRepoError("403 gated", response=_response(403)))
    assert hf.check_access() == "licence"
    assert not (config_dir() / "hf-access.yaml").exists()
    _auth(monkeypatch, HfHubHTTPError("401 Client Error", response=_response(401)))
    assert hf.check_access() == "bad_token"
    calls = _auth(monkeypatch, None)
    assert hf.check_access() == "ok"
    assert calls[0][0] == hf.SFX_REPO == "stabilityai/stable-audio-3-small-sfx"
    marker = yaml.safe_load((config_dir() / "hf-access.yaml").read_text())
    assert marker["repo"] == hf.SFX_REPO and marker["ok_at"]
    assert "hf_test" not in (config_dir() / "hf-access.yaml").read_text()
    _auth(monkeypatch, GatedRepoError("403 gated", response=_response(403)))
    assert hf.check_access() == "licence"                 # a refused check forgets an old ok
    assert not (config_dir() / "hf-access.yaml").exists()


def test_check_access_unreachable_is_a_plain_error(monkeypatch):
    _signed_in()
    _auth(monkeypatch, httpx2.ConnectError("no route"))
    with pytest.raises(hf.HFUnreachable) as e:
        hf.check_access()
    assert "Hugging Face" in str(e.value)


def test_has_token():
    assert hf.has_token() is False
    _signed_in()
    assert hf.has_token() is True


def test_sound_ready_reasons(tmp_path, no_fake, real_sound_ready):
    assert hf.sound_ready(str(tmp_path / "nowhere")) == "Stable Audio isn't installed"
    runtime = str(_installed(tmp_path))
    assert hf.sound_ready(runtime) == "Sign in to Hugging Face on the Setup page"
    _signed_in()
    assert hf.sound_ready(runtime) == "Accept the Stable Audio licence on the Setup page"


def test_sound_ready_after_access_marker(tmp_path, no_fake, real_sound_ready):
    runtime = str(_installed(tmp_path))
    _signed_in()
    (config_dir()).mkdir(parents=True, exist_ok=True)
    (config_dir() / "hf-access.yaml").write_text(yaml.safe_dump({"repo": "someone/else", "ok_at": "x"}))
    assert hf.sound_ready(runtime) is not None
    (config_dir() / "hf-access.yaml").write_text(yaml.safe_dump({"repo": hf.SFX_REPO, "ok_at": "x"}))
    assert hf.sound_ready(runtime) is None


def test_sound_ready_when_the_model_is_already_cached(tmp_path, no_fake, real_sound_ready):
    runtime = str(_installed(tmp_path))
    _signed_in()
    snap = Path(constants.HF_HUB_CACHE) / "models--stabilityai--stable-audio-3-small-sfx" / "snapshots" / "abc"
    snap.mkdir(parents=True)
    assert hf.sound_ready(runtime) is None


def test_sound_ready_fake_sound_is_always_ready(tmp_path, no_fake, real_sound_ready, monkeypatch):
    monkeypatch.setenv("ACS_FAKE_SOUND", "1")
    assert hf.sound_ready(str(tmp_path / "nowhere")) is None


def test_save_token_uses_login_without_git(monkeypatch):
    seen = []
    monkeypatch.setattr(huggingface_hub, "login", lambda **kw: seen.append(kw))
    hf.save_token("  hf_abc \n")
    assert seen == [{"token": "hf_abc", "add_to_git_credential": False}]


def test_save_token_bad_token(monkeypatch):
    def refuse(**kw):
        raise HfHubHTTPError("401 Client Error: Invalid credentials", response=_response(401))
    monkeypatch.setattr(huggingface_hub, "login", refuse)
    with pytest.raises(hf.BadToken):
        hf.save_token("hf_nope")


def test_save_token_never_logged(monkeypatch, caplog, capsys):
    def fake_login(token, add_to_git_credential):
        logging.getLogger("huggingface_hub").info("Token is valid.")
        Path(constants.HF_TOKEN_PATH).write_text(token)
    monkeypatch.setattr(huggingface_hub, "login", fake_login)
    _auth(monkeypatch, None)
    caplog.set_level(logging.DEBUG)
    r = runner.invoke(app, ["setup", "huggingface"], input="hf_secret\n")
    assert r.exit_code == 0, r.output
    out = r.output + capsys.readouterr().out + caplog.text
    assert "hf_secret" not in out
    assert "Signed in" in out
    for f in config_dir().rglob("*"):
        if f.is_file():
            assert "hf_secret" not in f.read_text()


def test_setup_huggingface_says_what_is_missing(monkeypatch):
    monkeypatch.setattr(huggingface_hub, "login",
                        lambda token, add_to_git_credential: Path(constants.HF_TOKEN_PATH).write_text(token))
    _auth(monkeypatch, GatedRepoError("403 gated", response=_response(403)))
    r = runner.invoke(app, ["setup", "huggingface"], input="hf_secret\n")
    assert r.exit_code == 1
    assert hf.LICENCE_URL in r.output and "acs setup huggingface --check" in r.output
    assert "hf_secret" not in r.output
    _auth(monkeypatch, None)
    r = runner.invoke(app, ["setup", "huggingface", "--check"])     # no prompt: the saved token is checked
    assert r.exit_code == 0 and "Signed in" in r.output


def test_setup_huggingface_bad_token(monkeypatch):
    def refuse(**kw):
        raise HfHubHTTPError("401 Client Error", response=_response(401))
    monkeypatch.setattr(huggingface_hub, "login", refuse)
    r = runner.invoke(app, ["setup", "huggingface"], input="hf_wrong\n")
    assert r.exit_code == 1 and "didn't accept that token" in r.output and "hf_wrong" not in r.output


@pytest.mark.parametrize("reason,line", [
    (hf.NOT_INSTALLED, "Skipped: install Stable Audio on Setup to add sound."),
    (hf.NOT_SIGNED_IN, "Skipped: sign in to Hugging Face on Setup to add sound."),
    (hf.NO_LICENCE, "Skipped: accept the Stable Audio licence on Setup to add sound."),
])
def test_skipped_line(reason, line):
    assert hf.skipped_line(reason) == line
    assert hf.skipped_why(reason) == line[len("Skipped: "):-1]


def test_one_licence_url():
    from filmkit.audio import sfx
    assert sfx.LICENCE_URL is hf.LICENCE_URL


def test_huggingface_hub_floor_is_the_locked_minor():
    """hf.py uses auth_check, get_token and login as they are in the locked release: the floor says so."""
    import re
    import tomllib
    root = Path(__file__).resolve().parent.parent
    deps = tomllib.loads((root / "pyproject.toml").read_text())["project"]["dependencies"]
    floor = next(re.match(r"huggingface_hub>=([\d.]+)$", d).group(1) for d in deps if d.startswith("huggingface_hub"))
    lock = tomllib.loads((root / "uv.lock").read_text())
    locked = next(p["version"] for p in lock["package"] if p["name"] == "huggingface-hub")
    assert floor == ".".join(locked.split(".")[:2]), (floor, locked)
