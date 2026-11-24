"""Shared machinery for in-place edits: the patch (set / expect), its errors, effects and YAML helpers.
Used by filmkit.edit and by the story edits; it knows nothing about either project kind."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

import pydantic
import yaml

from .project import atomic_write_text

MAX_TEXT = 4000


class EditError(Exception):
    pass


class EditInvalid(EditError):
    def __init__(self, fields: dict[str, str]):
        self.fields = dict(fields)
        super().__init__("; ".join(f"{p}: {m}" for p, m in self.fields.items()))


class EditConflict(EditError):
    def __init__(self, current: dict[str, object]):
        self.current = dict(current)
        super().__init__("changed on disk since you opened it")


class EditBroken(EditError):
    def __init__(self, path: Path, error: str):
        self.path = Path(path)
        self.error = error
        super().__init__(f"fix {self.path.name} first: {error}")


@dataclass
class EditResult:
    changed: list[str]
    effects: list[str]
    notes: list[str]


def check_request(set_: dict, expect: dict, allowed: Iterable[str]) -> None:
    allowed = set(allowed)
    for path in set_:
        if path not in allowed:
            raise EditInvalid({path: "can't be edited"})
    if set(expect) != set(set_):
        raise EditInvalid({"expect": "must name exactly the fields being set"})
    for path, value in set_.items():
        if isinstance(value, str) and len(value) > MAX_TEXT:
            raise EditInvalid({path: f"is longer than {MAX_TEXT} characters"})


def _steps(data, path: str):
    parts = path.split(".")
    for part in parts[:-1]:
        data = _child(data, part)
    return data, parts[-1]


def _child(data, part: str):
    if isinstance(data, list):
        return data[int(part) - 1]
    return data[part]


def get_path(data, path: str):
    """The value at a dotted path (a numeric segment indexes a list, 1-based); None when it is absent."""
    try:
        parent, last = _steps(data, path)
        return _child(parent, last)
    except (KeyError, IndexError, ValueError, TypeError):
        return None


def set_path(data, path: str, value) -> None:
    try:
        parent, last = _steps(data, path)
        if isinstance(parent, list):
            parent[int(last) - 1] = value
        else:
            parent[last] = value
    except (KeyError, IndexError, ValueError, TypeError):
        raise EditInvalid({path: "no such field"}) from None


def apply_patch(data: dict, set_: dict, expect: dict) -> list[str]:
    """Check every path's current value against `expect`, then set them all. Returns the paths whose value
    actually changed, in `set_` order."""
    if any(get_path(data, p) != expect[p] for p in set_):
        raise EditConflict({p: get_path(data, p) for p in set_})
    changed = [p for p, v in set_.items() if get_path(data, p) != v]
    for p in set_:
        set_path(data, p, set_[p])
    return changed


def effects(before: dict[str, str], after: dict[str, str]) -> list[str]:
    stale = [f"{key} is now stale ({after[key]})" for key in sorted(after.keys() - before.keys())]
    fresh = [f"{key} is fresh again" for key in sorted(before.keys() - after.keys())]
    return stale + fresh


def read_mapping(path: Path) -> dict:
    try:
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as e:
        raise EditBroken(path, str(e)) from e
    if not isinstance(data, dict):
        raise EditBroken(path, "expected a mapping")
    return data


def write_mapping(path: Path, data: dict) -> None:
    atomic_write_text(Path(path), yaml.safe_dump(data, sort_keys=False, allow_unicode=True))


def field_errors(e: pydantic.ValidationError, prefix: str = "", line_base: int = 0) -> dict[str, str]:
    out: dict[str, str] = {}
    for err in e.errors():
        parts = [prefix] if prefix else []
        parts += [str(x + line_base if isinstance(x, int) and line_base == 1 else x) for x in err["loc"]]
        out.setdefault(".".join(parts), err["msg"].removeprefix("Value error, "))
    return out
