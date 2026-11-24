from __future__ import annotations

import fcntl
import os
import re
from contextlib import contextmanager
from pathlib import Path
from typing import Callable, Iterator

import yaml
from pydantic import ValidationError

from .audio.engines import with_legacy_engine
from .errors import plain_validation
from .models import Character, Film, Location, Shot, Style, TakeRecord

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
_PREFIX = {"keyframe": "k", "video": "v"}
_TAKE_NUM_RE = re.compile(r"^[kv](\d{3,})")
_TAKE_SIDECAR_RE = re.compile(r"^[kv]\d{3,}\.json$")


class ProjectError(Exception):
    pass


def atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def _load_yaml(path: Path):
    if not path.exists():
        raise ProjectError(f"missing file: {path}")
    try:
        return yaml.safe_load(path.read_text())
    except yaml.YAMLError as e:
        raise ProjectError(f"invalid YAML in {path}: {e}") from e


def _parse(model, data, path: Path):
    try:
        return model.model_validate(data)
    except ValidationError as e:
        raise ProjectError(plain_validation(e, path)) from e


def _images(folder: Path) -> list[Path]:
    if not folder.is_dir():
        return []
    return sorted(f for f in folder.iterdir() if f.suffix.lower() in IMAGE_EXTS)


def _read_shots(root: Path) -> list[Shot]:
    path = root / "shots.yaml"
    if not path.exists():
        return []
    raw = _load_yaml(path) or []
    return [_parse(Shot, s, path) for s in raw]


def _write_shots(root: Path, shots: list[Shot]) -> None:
    data = [s.model_dump(mode="json") for s in shots]
    atomic_write_text(root / "shots.yaml", yaml.safe_dump(data, sort_keys=False, allow_unicode=True))


@contextmanager
def file_lock(path: Path) -> Iterator[None]:
    """Hold the hidden `.<name>.lock` beside `path` exclusively for the duration of the with-block, so a read-modify-write of
    `path` is never interleaved with another writer's."""
    path = Path(path)
    lock_path = path.with_name("." + path.name + ".lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with open(lock_path, "w") as lock_file:
        fcntl.flock(lock_file, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock_file, fcntl.LOCK_UN)


@contextmanager
def _shots_lock(root: Path) -> Iterator[None]:
    """Hold the shots.yaml lock exclusively, so a read-modify-write of shots.yaml (update_shot,
    rewrite_shots) is never interleaved with another writer's."""
    with file_lock(root / "shots.yaml"):
        yield


def load_film(root: Path) -> Film:
    """Parse and validate just `film.yaml`, resolving `root` the same way `Project.load`
    does. Raises `ProjectError` on a missing or invalid file. Used by callers (like a
    script breakdown) that need only the film config and must keep working even when
    the rest of the project (bible, shots) is incomplete or not yet written."""
    root = Path(root).resolve()
    data = _load_yaml(root / "film.yaml")
    if isinstance(data, dict):   # a film from before the engine setting keeps its engine (see engines.py)
        data = {**data, "audio": with_legacy_engine(data.get("audio"))}
    return _parse(Film, data, root / "film.yaml")


def read_bible(root: Path) -> tuple[Style | None, dict[str, Character], dict[str, Location]]:
    """Parse the bible the same way Project.load does, except a missing style.yaml gives
    None instead of raising, so callers (like a breakdown reading an in-progress project)
    can tell 'no style yet' from 'invalid style'."""
    root = Path(root)
    sp = root / "bible/style/style.yaml"
    style = _parse(Style, _load_yaml(sp), sp) if sp.exists() else None
    characters: dict[str, Character] = {}
    locations: dict[str, Location] = {}
    for sub, fname, model, target in [
        ("characters", "character.yaml", Character, characters),
        ("locations", "location.yaml", Location, locations),
    ]:
        base = root / "bible" / sub
        for d in sorted(base.iterdir()) if base.is_dir() else []:
            if d.is_dir():
                target[d.name] = _parse(model, _load_yaml(d / fname), d / fname)
    return style, characters, locations


def rewrite_shots(root: Path, fn: Callable[[list[Shot]], list[Shot]]) -> list[Shot]:
    """Read-modify-write the whole shots.yaml, under the same lock update_shot uses. Calls
    fn(current_shots) and writes whatever it returns; writes nothing if fn raises. A missing
    shots.yaml reads as []."""
    root = Path(root)
    with _shots_lock(root):
        shots = fn(_read_shots(root))
        _write_shots(root, shots)
    return shots


class Project:
    def __init__(self, root, film, style, characters, locations, shots):
        self.root: Path = root
        self.film: Film = film
        self.style: Style = style
        self.characters: dict[str, Character] = characters
        self.locations: dict[str, Location] = locations
        self.shots: list[Shot] = shots

    @classmethod
    def load(cls, root: Path) -> "Project":
        # Resolved once, here, so every path derived from the root is absolute: a
        # `-p my-film` on the command line would otherwise put relative paths into
        # the reviewer's prompt, which it reads from a different working directory.
        root = Path(root).resolve()
        film = load_film(root)
        style, characters, locations = read_bible(root)
        if style is None:
            sp = root / "bible/style/style.yaml"
            raise ProjectError(f"missing file: {sp}")
        # A loadable project has a shot list. `_read_shots` itself stays lenient about a
        # missing file, for the breakdown's own reads (rewrite_shots, the assembler),
        # which run before there is one.
        shots_path = root / "shots.yaml"
        if not shots_path.exists():
            raise ProjectError(f"missing file: {shots_path}")
        shots = _read_shots(root)
        return cls(root, film, style, characters, locations, shots)

    # --- shots -----------------------------------------------------------
    def shot(self, shot_id: str) -> Shot:
        for s in self.shots:
            if s.id == shot_id:
                return s
        raise ProjectError(f"unknown shot '{shot_id}'")

    def previous_shot(self, shot_id: str) -> Shot | None:
        ids = [s.id for s in self.shots]
        i = ids.index(self.shot(shot_id).id)
        return self.shots[i - 1] if i > 0 else None

    def save_shots(self) -> None:
        """Rewrite the whole shots.yaml from the in-memory list. For callers that own the
        whole file outright (tests, scaffold). Pipeline/state code must use update_shot
        instead, so a concurrent writer's change is never clobbered by a stale in-memory copy."""
        _write_shots(self.root, self.shots)

    def update_shot(self, shot_id: str, fn: Callable[[Shot], None]) -> Shot:
        """Read-modify-write exactly one shot in shots.yaml, under an exclusive lock held for
        the whole operation, so a concurrent writer (another terminal running `approve`, or
        later the web UI) can never have its change silently erased by a batch that loaded the
        project earlier and is still rewriting a stale in-memory copy (see I-1).

        Reloads shots.yaml from disk, applies fn(shot) to the freshly-loaded shot, saves, and
        refreshes self.shots so this Project's in-memory state stays current. Raises
        ProjectError if fn raises, or if shot_id is not found, without writing anything."""
        with _shots_lock(self.root):
            shots = _read_shots(self.root)
            shot = next((s for s in shots if s.id == shot_id), None)
            if shot is None:
                raise ProjectError(f"unknown shot '{shot_id}'")
            fn(shot)
            _write_shots(self.root, shots)
        self.shots = shots
        return shot

    # --- references ------------------------------------------------------
    def style_refs(self) -> list[Path]:
        return _images(self.root / "bible/style")

    def character_refs(self, cid: str) -> list[Path]:
        return _images(self.root / "bible/characters" / cid / "refs")

    def location_refs(self, lid: str) -> list[Path]:
        return _images(self.root / "bible/locations" / lid / "refs")

    # --- takes -----------------------------------------------------------
    def take_dir(self, shot_id: str, kind: str) -> Path:
        d = self.root / "takes" / shot_id / kind
        d.mkdir(parents=True, exist_ok=True)
        return d

    def review_path(self, shot_id: str, take_id: str) -> Path:
        """Return the path to a take's review file (not created)."""
        kind = self._kind_of(take_id)
        return self.take_dir(shot_id, kind) / f"{take_id}.review.json"

    def frames_dir(self, shot_id: str, take_id: str) -> Path:
        """Return the path to a take's frames directory (not created)."""
        kind = self._kind_of(take_id)
        return self.take_dir(shot_id, kind) / f"{take_id}.frames"

    def _kind_of(self, take_id: str) -> str:
        return "keyframe" if take_id.startswith("k") else "video"

    def next_take_id(self, shot_id: str, kind: str) -> str:
        # Scan every file for this shot/kind (sidecars *and* media, e.g. a k*.png, v*.mp4 or
        # v*_last.png left behind by a job that crashed before its sidecar was written) and use
        # max(existing take number) + 1, so a deleted or orphaned take is never reused/overwritten.
        prefix = _PREFIX[kind]
        max_n = 0
        for f in self.take_dir(shot_id, kind).iterdir():
            if not f.is_file() or f.name[0] != prefix:
                continue
            m = _TAKE_NUM_RE.match(f.name)
            if m:
                max_n = max(max_n, int(m.group(1)))
        return f"{prefix}{max_n + 1:03d}"

    def write_take(self, rec: TakeRecord) -> None:
        path = self.take_dir(rec.shot_id, rec.kind) / f"{rec.take_id}.json"
        atomic_write_text(path, rec.model_dump_json(indent=2))

    def read_take(self, shot_id: str, take_id: str) -> TakeRecord:
        path = self.take_dir(shot_id, self._kind_of(take_id)) / f"{take_id}.json"
        if not path.exists():
            raise ProjectError(f"shot '{shot_id}' has no take '{take_id}'")
        return TakeRecord.model_validate_json(path.read_text())

    def list_takes(self, shot_id: str, kind: str) -> list[TakeRecord]:
        files = sorted(self.take_dir(shot_id, kind).glob(f"{_PREFIX[kind]}[0-9]*.json"))
        # Filter to only real sidecar files (^[kv]\d{3,}\.json$), not other JSON files
        files = [f for f in files if _TAKE_SIDECAR_RE.match(f.name)]
        return [TakeRecord.model_validate_json(f.read_text()) for f in files]

    def take_file(self, shot_id: str, take_id: str) -> Path:
        rec = self.read_take(shot_id, take_id)
        if rec.outcome != "ok" or not rec.file:
            raise ProjectError(f"take '{take_id}' of shot '{shot_id}' has no media (failed take)")
        return self.take_dir(shot_id, rec.kind) / rec.file

    def last_frame(self, shot_id: str, video_take_id: str) -> Path:
        return self.take_dir(shot_id, "video") / f"{video_take_id}_last.png"

    # --- validation ------------------------------------------------------
    def _take_ok(self, shot_id: str, take_id: str) -> bool:
        try:
            return self.take_file(shot_id, take_id).exists()
        except ProjectError:
            return False

    def _dialogue_take_ok(self, shot_id: str, take_id: str) -> bool:
        # Lazy import: filmkit.audio.* may import filmkit.project at module level, so
        # project.py must only reach for it inside a function (circular-import rule).
        from .audio import takes

        try:
            rec = takes.read_dialogue_take(self.root, shot_id, take_id)
        except (ProjectError, ValidationError):
            return False
        if rec.outcome != "ok" or not rec.file:
            return False
        return (takes.dialogue_dir(self.root, shot_id) / rec.file).exists()

    def validate(self) -> list[str]:
        # Lazy import: filmkit.audio.* may import filmkit.project at module level, so
        # project.py must only reach for it inside a function (circular-import rule).
        from .audio.lines import LineProblem, shot_line

        problems: list[str] = []
        seen: set[str] = set()
        used_chars: set[str] = set()
        for i, s in enumerate(self.shots):
            if s.id in seen:
                problems.append(f"duplicate shot id '{s.id}'")
            seen.add(s.id)
            for c in s.characters:
                if c not in self.characters:
                    problems.append(f"shot {s.id}: unknown character '{c}'")
                else:
                    used_chars.add(c)
            if s.location and s.location not in self.locations:
                problems.append(f"shot {s.id}: unknown location '{s.location}'")
            if i == 0 and s.start_from == "previous_shot":
                problems.append(f"shot {s.id}: first shot cannot start from previous_shot")
            for kind, tid in (("keyframe", s.approved.keyframe), ("video", s.approved.video)):
                if tid and not self._take_ok(s.id, tid):
                    problems.append(f"shot {s.id}: approved {kind} take '{tid}' is missing or failed")
            if s.end_frame and s.end_frame != "hold" and not self._take_ok(s.id, s.end_frame):
                problems.append(f"shot {s.id}: end_frame take '{s.end_frame}' is missing or failed")
            if s.approved.dialogue and not self._dialogue_take_ok(s.id, s.approved.dialogue):
                problems.append(f"shot {s.id}: approved dialogue take '{s.approved.dialogue}' is missing or failed")
            try:
                shot_line(self, s)
            except LineProblem as e:
                problems.append(f"shot {s.id}: dialogue — {e.message}")
        for c in sorted(used_chars):
            if not self.character_refs(c):
                arg = f"character:{c}" if c in self.locations else c
                problems.append(f"character '{c}' has no reference images in bible/characters/{c}/refs — run acs film sheets draw {arg}")
        return problems

    def location_warnings(self) -> list[str]:
        """Used locations with no reference image. Warnings only: keyframes still run without one."""
        used = sorted({s.location for s in self.shots if s.location and s.location in self.locations})
        return [f"location '{loc}' has no reference image — run acs film sheets draw "
                f"{'location:' + loc if loc in self.characters else loc}"
                for loc in used if not self.location_refs(loc)]


def split_export_problems(problems: list[str]) -> tuple[list[str], list[str]]:
    """Split `Project.validate()` problems for `export`: reference images are only
    needed to generate keyframes, not to export a timeline, so "no reference images"
    problems are warnings and everything else still blocks export.

    Returns `(blocking, warnings)`.
    """
    blocking = [p for p in problems if "has no reference images in" not in p]
    warnings = [p for p in problems if "has no reference images in" in p]
    return blocking, warnings
