"""Hugging Face sign-in for Stable Audio 3, whose model is gated: the licence is accepted once on huggingface.co, and
the runtime downloads it with the token huggingface_hub keeps.

The token is handed only to huggingface_hub (which sends it to huggingface.co and stores it in its own token file);
ACS never logs, prints, returns or stores it. What ACS keeps is `config_dir()/hf-access.yaml`, a note that the
access check passed, so `sound_ready` can answer without the network."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

import huggingface_hub as hub
import yaml

from .env import env_flag
from .settings import config_dir

SFX_REPO = "stabilityai/stable-audio-3-small-sfx"
LICENCE_URL = f"https://huggingface.co/{SFX_REPO}"
TOKENS_URL = "https://huggingface.co/settings/tokens"

Access = Literal["ok", "no_token", "bad_token", "licence"]

NOT_INSTALLED = "Stable Audio isn't installed"
NOT_SIGNED_IN = "Sign in to Hugging Face on the Setup page"
NO_LICENCE = "Accept the Stable Audio licence on the Setup page"
UNREACHABLE = "Can't reach Hugging Face — check the internet connection and try again."
_SKIPPED_WHY = {NOT_INSTALLED: "install Stable Audio on Setup to add sound",
                NOT_SIGNED_IN: "sign in to Hugging Face on Setup to add sound",
                NO_LICENCE: "accept the Stable Audio licence on Setup to add sound"}


class HFUnreachable(Exception):
    """huggingface.co couldn't be asked (offline, or it answered with an error that says nothing about the token)."""


class BadToken(Exception):
    """Hugging Face refused the token."""


def _status(e: BaseException) -> int | None:
    response = getattr(e, "response", None)
    return getattr(response, "status_code", None)


def _marker() -> Path:
    return config_dir() / "hf-access.yaml"


def has_token() -> bool:
    try:
        return bool(hub.get_token())
    except Exception:               # e.g. an OIDC exchange that fails: not signed in as far as ACS can tell
        return False


def save_token(token: str) -> None:
    """Sign in with `token` through huggingface_hub (which checks it with huggingface.co and saves it in its own token
    file). Raises BadToken when it is refused, HFUnreachable when huggingface.co can't be asked."""
    from huggingface_hub.errors import HfHubHTTPError
    token = token.strip()
    if not token:
        raise BadToken("no token given")
    try:
        hub.login(token=token, add_to_git_credential=False)
    except HfHubHTTPError as e:     # `from None`: no error raised here carries the request that held the token
        if _status(e) in (400, 401, 403):
            raise BadToken("Hugging Face didn't accept that token") from None
        raise HFUnreachable(UNREACHABLE) from None
    except ValueError:              # an organisation token, or one huggingface_hub calls invalid
        raise BadToken("Hugging Face didn't accept that token") from None
    except Exception:
        raise HFUnreachable(UNREACHABLE) from None


def forget_access() -> None:
    _marker().unlink(missing_ok=True)


def check_access(repo: str = SFX_REPO) -> Access:
    """Ask huggingface.co whether the saved token may download `repo`. Records an "ok" in hf-access.yaml and forgets
    it on any other answer. Raises HFUnreachable when huggingface.co can't be asked."""
    from huggingface_hub.errors import GatedRepoError, HfHubHTTPError
    if not has_token():
        return "no_token"
    try:
        hub.auth_check(repo)
    except GatedRepoError:
        forget_access()
        return "licence"
    except HfHubHTTPError as e:
        if _status(e) in (401, 403):
            forget_access()
            return "bad_token"
        raise HFUnreachable(UNREACHABLE) from None
    except Exception:
        raise HFUnreachable(UNREACHABLE) from None
    path = _marker()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".yaml.tmp")
    tmp.write_text(yaml.safe_dump({"repo": repo, "ok_at": datetime.now(timezone.utc).isoformat(timespec="seconds")},
                                  sort_keys=False), encoding="utf-8")
    tmp.replace(path)
    return "ok"


def sign_in(token: str) -> Access:
    """Save the token, then check the licence: the whole Setup-page step."""
    if not token.strip():
        return "no_token"
    try:
        save_token(token)
    except BadToken:
        return "bad_token"
    return check_access()


def access_recorded(repo: str = SFX_REPO) -> bool:
    """True when the last access check for `repo` passed, or the model is already in the Hugging Face cache."""
    try:
        data = yaml.safe_load(_marker().read_text(encoding="utf-8"))
        if isinstance(data, dict) and data.get("repo") == repo:
            return True
    except (OSError, yaml.YAMLError):
        pass
    from huggingface_hub import constants
    snapshots = Path(constants.HF_HUB_CACHE) / ("models--" + repo.replace("/", "--")) / "snapshots"
    try:
        return any(snapshots.iterdir())
    except OSError:
        return False


def local_status() -> Access:
    """The access status without the network: a token that hasn't passed a check yet counts as "licence"."""
    if not has_token():
        return "no_token"
    return "ok" if access_recorded() else "licence"


def skipped_why(reason: str) -> str:
    """What to do about a `sound_ready` reason, as a clause: "sign in to Hugging Face on Setup to add sound"."""
    return _SKIPPED_WHY.get(reason) or (reason[:1].lower() + reason[1:]).rstrip(".")


def skipped_line(reason: str) -> str:
    """The one line a skipped Sound step shows (stages, the render note, the auto log)."""
    return f"Skipped: {skipped_why(reason)}."


def sound_ready(runtime: str) -> str | None:
    """None when Stable Audio can make sound on this Mac (installed, signed in, licence accepted), else why not.
    Local only: no network. Fake sound (ACS_FAKE or ACS_FAKE_SOUND) is always ready."""
    if env_flag("FAKE") or env_flag("FAKE_SOUND"):
        return None
    from .audio.sfx import StableAudioBackend
    if StableAudioBackend(runtime).check():
        return NOT_INSTALLED
    if not has_token():
        return NOT_SIGNED_IN
    if not access_recorded():
        return NO_LICENCE
    return None
