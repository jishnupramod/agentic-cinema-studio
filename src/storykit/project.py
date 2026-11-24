from __future__ import annotations

import hashlib
import json
import re
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Callable, Iterator, TypeVar

import yaml
from pydantic import BaseModel, ValidationError

from filmkit.audio.engines import with_legacy_engine
from filmkit.errors import plain_validation
from filmkit.project import atomic_write_text, file_lock

from .models import Beat, CastEntry, Story, Storyboard

if TYPE_CHECKING:
    from filmkit.brain.runner import RunnerStats

T = TypeVar("T", bound=BaseModel)


class StoryError(Exception):
    pass


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def sha256_file(path: Path) -> str | None:
    path = Path(path)
    if not path.is_file():
        return None
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _read_yaml(path: Path):
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8"))
    except OSError as e:
        raise StoryError(f"cannot read {path}: {e}") from e
    except yaml.YAMLError as e:
        raise StoryError(f"invalid YAML in {path}: {e}") from e


def _parse(model: type[T], data, path: Path) -> T:
    try:
        return model.model_validate(data)
    except ValidationError as e:
        label = f"{path.parent.name}/{path.name}" if path.name == "cast.yaml" else None
        raise StoryError(plain_validation(e, path, label)) from e


def _dump(model: BaseModel) -> str:
    return yaml.safe_dump(model.model_dump(mode="json"), sort_keys=False, allow_unicode=True)


@contextmanager
def _board_lock(root: Path) -> Iterator[None]:
    """Hold the storyboard.yaml lock exclusively so a read-modify-write of storyboard.yaml is
    never interleaved with another writer's."""
    with file_lock(root / "storyboard.yaml"):
        yield


class StoryProject:
    def __init__(self, root: Path, story: Story):
        self.root = root
        self.story = story

    @classmethod
    def load(cls, root) -> "StoryProject":
        root = Path(root).resolve()
        path = root / "story.yaml"
        if not path.is_file():
            raise StoryError(f"missing file: {path}")
        data = _read_yaml(path)
        if not isinstance(data, dict):
            raise StoryError(f"invalid {path}: expected a mapping")
        data = {**data, "voice": with_legacy_engine(data.get("voice"))}   # pre-engine stories keep their engine
        return cls(root, _parse(Story, data, path))

    # --- paths -----------------------------------------------------------
    @property
    def script_path(self) -> Path:
        return self.root / "script.md"

    @property
    def brief_path(self) -> Path:
        return self.root / "brief.md"

    @property
    def sources_path(self) -> Path:
        return self.root / "sources.md"

    @property
    def storyboard_path(self) -> Path:
        return self.root / "storyboard.yaml"

    @property
    def export_dir(self) -> Path:
        return self.root / "export"

    @property
    def logs_dir(self) -> Path:
        return self.root / "logs"

    def cast_dir(self, cid: str) -> Path:
        return self.root / "cast" / cid

    def voice_dir(self, cid: str) -> Path:
        return self.cast_dir(cid) / "voice"

    def sheet_path(self, cid: str) -> Path:
        return self.cast_dir(cid) / "sheet.png"

    def beat_images_dir(self, beat_id: str) -> Path:
        return self.root / "beats" / beat_id / "images"

    def line_dir(self, beat_id: str, n: int) -> Path:
        return self.root / "beats" / beat_id / "lines" / str(n)

    # --- cast ------------------------------------------------------------
    def cast(self) -> dict[str, CastEntry]:
        out: dict[str, CastEntry] = {}
        base = self.root / "cast"
        if not base.is_dir():
            return out
        for f in sorted(base.glob("*/cast.yaml")):
            out[f.parent.name] = _parse(CastEntry, _read_yaml(f), f)
        return out

    def write_cast_if_absent(self, cid: str, entry: CastEntry) -> bool:
        path = self.cast_dir(cid) / "cast.yaml"
        with file_lock(path):
            if path.exists():
                return False
            atomic_write_text(path, _dump(entry))
            return True

    def set_cast_sheet(self, cid: str, take_id: str) -> None:
        path = self.cast_dir(cid) / "cast.yaml"
        if not path.is_file():
            raise StoryError(f"no cast entry '{cid}'")
        with file_lock(path):
            data = _read_yaml(path)
            if not isinstance(data, dict):
                raise StoryError(f"invalid {path}: expected a mapping")
            data["sheet"] = take_id
            _parse(CastEntry, data, path)
            atomic_write_text(path, yaml.safe_dump(data, sort_keys=False, allow_unicode=True))

    def fill_cast_description(self, cid: str, description: str) -> bool:
        """Set `description` in cast/<cid>/cast.yaml only when it is blank there; every other field is
        kept as written. Returns whether the file changed."""
        path = self.cast_dir(cid) / "cast.yaml"
        if not description.strip() or not path.is_file():
            return False
        with file_lock(path):
            data = _read_yaml(path)
            if not isinstance(data, dict):
                raise StoryError(f"invalid {path}: expected a mapping")
            if str(data.get("description") or "").strip():
                return False
            data["description"] = description
            _parse(CastEntry, data, path)
            atomic_write_text(path, yaml.safe_dump(data, sort_keys=False, allow_unicode=True))
            return True

    def set_cast_description(self, cid: str, description: str) -> str:
        """Replace `description` in cast/<cid>/cast.yaml, keeping every other field as written. This
        overwrites the filmmaker's text, so only the unattended mode calls it. Returns the old text."""
        path = self.cast_dir(cid) / "cast.yaml"
        if not path.is_file():
            raise StoryError(f"no cast entry '{cid}'")
        with file_lock(path):
            data = _read_yaml(path)
            if not isinstance(data, dict):
                raise StoryError(f"invalid {path}: expected a mapping")
            old = str(data.get("description") or "")
            data["description"] = description
            _parse(CastEntry, data, path)
            atomic_write_text(path, yaml.safe_dump(data, sort_keys=False, allow_unicode=True))
            return old

    # --- storyboard ------------------------------------------------------
    def _read_board(self) -> Storyboard | None:
        path = self.storyboard_path
        if not path.is_file():
            return None
        return _parse(Storyboard, _read_yaml(path), path)

    def storyboard(self) -> Storyboard | None:
        return self._read_board()

    def save_storyboard(self, board: Storyboard, *, keep_prev: bool = False) -> None:
        """keep_prev: first copy an existing storyboard.yaml to storyboard.prev.yaml."""
        board = Storyboard.model_validate(board.model_dump())
        with _board_lock(self.root):
            if keep_prev and self.storyboard_path.is_file():
                atomic_write_text(self.root / "storyboard.prev.yaml",
                                  self.storyboard_path.read_text(encoding="utf-8"))
            atomic_write_text(self.storyboard_path, _dump(board))

    def update_beat(self, beat_id: str, fn: Callable[[Beat], None]) -> Beat:
        with _board_lock(self.root):
            board = self._read_board()
            beat = next((b for b in board.beats if b.id == beat_id), None) if board else None
            if beat is None:
                raise StoryError(f"no beat '{beat_id}'")
            fn(beat)
            try:
                board = Storyboard.model_validate(board.model_dump())
            except ValidationError as e:
                raise StoryError(f"invalid beat '{beat_id}': {e}") from e
            atomic_write_text(self.storyboard_path, _dump(board))
        return next(b for b in board.beats if b.id == beat_id)

    # --- takes -----------------------------------------------------------
    def next_id(self, folder: Path, prefix: str) -> str:
        pat = re.compile(rf"^{re.escape(prefix)}(\d{{3,}})(?:\.|$)")
        top = 0
        folder = Path(folder)
        if folder.is_dir():
            for f in folder.iterdir():
                m = pat.match(f.name)
                if m:
                    top = max(top, int(m.group(1)))
        return f"{prefix}{top + 1:03d}"

    def write_record(self, folder: Path, record: BaseModel, take_id: str) -> None:
        atomic_write_text(Path(folder) / f"{take_id}.yaml", _dump(record))

    def records(self, folder: Path, model: type[T]) -> list[T]:
        folder = Path(folder)
        if not folder.is_dir():
            return []
        prefix = model.model_fields["take_id"].metadata
        # id prefix comes from the model's take_id pattern (^i / ^t / ^s)
        letter = next(m.pattern for m in prefix if hasattr(m, "pattern"))[1]
        stem = re.compile(rf"^{letter}\d{{3,}}$")
        out = []
        for f in sorted(folder.glob("*.yaml")):
            if stem.match(f.stem):
                out.append(_parse(model, _read_yaml(f), f))
        return out

    # --- usage -----------------------------------------------------------
    def log_usage(self, command: str, stats: "RunnerStats | None") -> None:
        if stats is None:
            return
        self.logs_dir.mkdir(parents=True, exist_ok=True)
        line = {"command": command, "time": now(), "calls": stats.calls,
                "seconds": stats.seconds, "cost_usd": stats.cost_usd}
        with open(self.logs_dir / "usage.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(line) + "\n")

    def usage_totals(self) -> dict:
        totals = {"calls": 0, "seconds": 0.0, "cost_usd": 0.0}
        path = self.logs_dir / "usage.jsonl"
        if not path.is_file():
            return totals
        for raw in path.read_text(encoding="utf-8").splitlines():
            if not raw.strip():
                continue
            try:
                d = json.loads(raw)
            except json.JSONDecodeError:
                continue
            totals["calls"] += int(d.get("calls", 0))
            totals["seconds"] += float(d.get("seconds", 0.0))
            totals["cost_usd"] += float(d.get("cost_usd", 0.0))
        return totals
