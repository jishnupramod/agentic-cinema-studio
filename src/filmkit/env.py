"""Environment settings. `ACS_<NAME>` is the documented name; `FILMKIT_<NAME>` then `STORYKIT_<NAME>` still work."""
from __future__ import annotations

import os

_PREFIXES = ("ACS_", "FILMKIT_", "STORYKIT_")


def env_value(name: str) -> str | None:
    """The first non-empty value among `ACS_<name>`, `FILMKIT_<name>`, `STORYKIT_<name>`, else None."""
    for prefix in _PREFIXES:
        value = os.environ.get(prefix + name)
        if value:
            return value
    return None


def env_flag(name: str) -> bool:
    return env_value(name) == "1"
