"""This machine's studio/filmkit settings (not a project's): where ComfyUI's models folder is. One small YAML file
under `config_dir()`; reading it never creates anything."""
from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, ValidationError

from .env import env_value
from .project import atomic_write_text


class MachineSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    models_dir: str | None = None
    projects_dir: str | None = None


def config_dir() -> Path:
    env = env_value("CONFIG_DIR")
    return Path(env) if env else Path.home() / ".config" / "acs"


def legacy_settings_path() -> Path:
    return Path.home() / ".config" / "filmkit" / "settings.yaml"


def settings_path() -> Path:
    return config_dir() / "settings.yaml"


def load_settings() -> tuple[MachineSettings, str | None]:
    """The settings and, when the file is unreadable or invalid, a plain problem text (the defaults are used)."""
    path = settings_path()
    if not path.exists() and env_value("CONFIG_DIR") is None and legacy_settings_path().exists():
        path = legacy_settings_path()
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return MachineSettings(), None
    except (OSError, UnicodeDecodeError) as e:
        return MachineSettings(), f"can't read {path}: {e}"
    try:
        data = yaml.safe_load(text)
        return MachineSettings.model_validate(data or {}), None
    except (yaml.YAMLError, ValidationError, TypeError) as e:
        first = str(e).strip().splitlines()[0] if str(e).strip() else type(e).__name__
        return MachineSettings(), f"{path} is not valid settings ({first}); using the defaults"


def save_settings(s: MachineSettings) -> None:
    atomic_write_text(settings_path(), yaml.safe_dump(s.model_dump(), sort_keys=False, allow_unicode=True))


def default_projects() -> Path:
    return Path.home() / "Movies" / "Agentic Cinema Studio"


DEFAULT_PROJECTS = default_projects()  # for display; code that must follow HOME calls default_projects()


def projects_dir(settings: MachineSettings) -> Path:
    return Path(settings.projects_dir).expanduser() if settings.projects_dir else default_projects()


def _holds_projects(folder: Path) -> bool:
    return (folder / "films").is_dir() or (folder / "stories").is_dir()


def ensure_projects_folder(settings: MachineSettings) -> Path:
    root = projects_dir(settings)
    (root / "stories").mkdir(parents=True, exist_ok=True)
    (root / "films").mkdir(parents=True, exist_ok=True)
    return root


def resolve_root(explicit: Path | None, cwd: Path, settings: MachineSettings) -> Path:
    """--root, else the current folder when it holds films/ or stories/, else the projects folder (created)."""
    if explicit is not None:
        return explicit
    if _holds_projects(cwd):
        return cwd
    return ensure_projects_folder(settings)


def existing_root(cwd: Path, settings: MachineSettings) -> Path | None:
    """The folder `resolve_root` would use without --root, or None when that is the projects folder and it doesn't
    exist yet. Creates nothing (for the doctor, which only reads)."""
    if _holds_projects(cwd):
        return cwd
    root = projects_dir(settings)
    return root if root.is_dir() else None


def place_new(name: Path | str, kind: Literal["story", "film"], cwd: Path, settings: MachineSettings) -> Path:
    """Where a new project goes: a bare name lands in the folder's stories/ or films/ (the current folder when it
    holds them, else the projects folder); anything with a path in it (`./x`, `/x`, `a/b`) is used as given."""
    text = str(name)
    if len(Path(text).parts) != 1 or text.startswith(".") or Path(text).is_absolute():
        p = Path(text).expanduser()
        return p if p.is_absolute() else (cwd / p).resolve()
    base = cwd if _holds_projects(cwd) else projects_dir(settings)
    return base / ("stories" if kind == "story" else "films") / text
