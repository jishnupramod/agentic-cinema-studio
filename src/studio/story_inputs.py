"""A story's inputs — title, topic or script, aspect, minutes, style and the music/sound switches — editable from the
studio. Once the storyboard exists the aspect, the topic/script switch and the topic stay locked; a changed script
is applied by Storyboard's re-board (unchanged pictures and lines are kept). Files a change replaces are set aside
as *.prev.md, never deleted."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Callable, Literal

import pydantic
from pydantic import BaseModel, ConfigDict

from filmkit.errors import plain_validation
from filmkit.editcore import EditConflict, EditInvalid, field_errors, read_mapping, write_mapping
from filmkit.project import file_lock
from storykit.models import Story
from storykit.project import StoryError

from .actions import Refused
from .create import check_story_script, story_settings, text_field

BOARDED = "the storyboard exists"
LOCKED_FIELDS = ["aspect", "source", "topic"]
BUSY = "a job is running on this story — wait for it to finish (or stop it) before editing the inputs"
_BODY_KEYS = {"values", "version", "force"}
_VALUE_KEYS = {"title", "source", "topic", "script", "aspect", "minutes", "style", "music", "sound"}
_ORDER = ("title", "topic", "script", "aspect", "minutes", "style", "music", "sound")


class InputValues(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str
    source: Literal["topic", "script"]
    topic: str | None
    script: str | None          # for a topic story, the script Write made (None until it has run)
    aspect: str
    minutes: float
    style: str
    music: bool
    sound: bool


class InputsView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    editable: bool
    reason: str | None
    locked_fields: list[str]
    lock_reason: str | None
    values: InputValues
    version: str


def _read(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None
    except OSError as e:
        raise StoryError(f"cannot read {path}: {e}") from e


def _decode(path: Path, data: bytes | None) -> str | None:
    if data is None:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as e:
        raise StoryError(f"{path.name} is not UTF-8 text") from e


class _Current:
    """The inputs as they are on disk, and a version that changes whenever any of their files does."""

    def __init__(self, root: Path):
        self.story_path, self.brief_path, self.script_path = root / "story.yaml", root / "brief.md", root / "script.md"
        raw = [_read(p) for p in (self.story_path, self.brief_path, self.script_path)]
        h = hashlib.sha256()
        for part in raw:
            h.update(b"-" if part is None else b"+%d:" % len(part) + part)
        self.version = h.hexdigest()[:16]
        self.data = read_mapping(self.story_path)
        try:
            story = Story.model_validate(self.data)
        except pydantic.ValidationError as e:
            raise StoryError(plain_validation(e, self.story_path)) from e
        self.pace = story.pace
        self.brief = _decode(self.brief_path, raw[1])
        self.script = _decode(self.script_path, raw[2])
        self.values = InputValues(
            title=story.title, source="topic" if self.brief is not None else "script",
            topic=self.brief.rstrip("\n") if self.brief is not None else None, script=self.script,
            aspect=story.aspect, minutes=story.minutes, style=story.style,
            music=story.music.enabled, sound=story.sound.enabled)


def inputs_view(root: Path, *, busy: bool) -> InputsView:
    root = Path(root)
    cur = _Current(root)
    boarded = (root / "storyboard.yaml").exists()
    return InputsView(editable=not busy, reason=BUSY if busy else None,
                      locked_fields=list(LOCKED_FIELDS) if boarded else [], lock_reason=BOARDED if boarded else None,
                      values=cur.values, version=cur.version)


def _stage(path: Path, data: bytes) -> Path:
    """Write the new contents next to `path` (synced); the caller renames it into place."""
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    return tmp


def _aside_name(path: Path) -> Path:
    """script.md -> script.prev.md, or script.prev.2.md, .3, … so an earlier set-aside file is never replaced."""
    n, target = 1, path.with_name(f"{path.stem}.prev{path.suffix}")
    while os.path.lexists(target):
        n += 1
        target = path.with_name(f"{path.stem}.prev.{n}{path.suffix}")
    return target


def _norm(text: str) -> str:
    return text.replace("\r\n", "\n")


def _same(a: str | None, b: str | None) -> bool:
    """Equal apart from line endings (a browser text box always sends \\n)."""
    return a is not None and b is not None and _norm(a) == _norm(b)


def _validate(body) -> tuple[dict, str, bool]:
    if not isinstance(body, dict):
        raise EditInvalid({"body": "must be an object"})
    fields = {k: "unknown field" for k in sorted(set(body) - _BODY_KEYS)}
    values, version, force = body.get("values"), body.get("version"), body.get("force", False)
    if not isinstance(version, str):
        fields["version"] = "required"
    if not isinstance(values, dict):
        fields["values"] = "required"
        raise EditInvalid(fields)
    fields |= {k: "unknown field" for k in sorted(set(values) - _VALUE_KEYS)}
    out: dict = {"title": text_field(values, "title", fields, limit=200)}
    source = values.get("source")
    if source not in ("topic", "script"):
        fields["source"] = "topic or script"
    out["source"] = source
    out["topic"] = text_field(values, "topic", fields, required=source == "topic")
    out["script"] = text_field(values, "script", fields, required=source == "script")
    out |= story_settings(values | {"force": force}, fields)
    if fields:
        raise EditInvalid(fields)
    out["title"] = out["title"].strip()
    return out, version, force


def save_inputs(root: Path, body, *, busy: Callable[[], bool]) -> dict:
    """Apply the edited inputs. Refused when busy, EditConflict when the files changed since `version`,
    EditInvalid / ScriptCheckFailed (unless `force`) for bad values. Answers the new view, what changed and notes.

    For a topic story, `script` None leaves the written script alone and "" (blank) sets it aside."""
    root = Path(root)
    try:
        new, version, force = _validate(body)
    except EditInvalid as e:
        if e.fields.get("script") == "can't be blank" and (root / "storyboard.yaml").exists():
            e.fields["script"] = f"can't be blank once {BOARDED}"
            raise EditInvalid(e.fields) from e
        raise
    with file_lock(root / "story.yaml"):
        if busy():
            raise Refused(BUSY)
        cur = _Current(root)
        if version != cur.version:
            raise EditConflict(cur.values.model_dump())
        boarded = (root / "storyboard.yaml").exists()
        if boarded:
            bad = {}
            if new["aspect"] != cur.values.aspect:
                bad["aspect"] = f"locked: {BOARDED}"
            if new["source"] != cur.values.source:
                bad["source"] = f"locked: {BOARDED}"
            elif new["source"] == "topic" and _norm(new["topic"] or "").strip() != _norm(cur.brief or "").strip():
                bad["topic"] = f"locked: {BOARDED}"
            if new["script"] is not None and not new["script"].strip():
                bad["script"] = f"can't be blank once {BOARDED}"
            if bad:
                raise EditInvalid(bad)

        write_script = set_aside_script = write_brief = set_aside_brief = False
        if new["source"] == "script":
            write_script = not _same(new["script"], cur.script)
            set_aside_brief = cur.brief is not None
        else:
            write_brief = cur.brief is None or _norm(new["topic"]).strip() != _norm(cur.brief).strip()
            if cur.script is not None:
                if write_brief or (new["script"] is not None and not new["script"].strip()):
                    set_aside_script = True
                elif new["script"] is not None and not _same(new["script"], cur.script):
                    write_script = True
        if write_script and not force:
            check_story_script(new["script"], cur.pace)

        changed: list[str] = []
        data = cur.data
        for key in ("title", "aspect", "minutes", "style"):
            if getattr(cur.values, key) != new[key]:
                data[key] = new[key]
                changed.append(key)
        for key in ("music", "sound"):
            if getattr(cur.values, key) != new[key]:
                block = data.get(key) if isinstance(data.get(key), dict) else {}
                data[key] = block | {"enabled": new[key]}
                changed.append(key)
        if changed:
            try:
                Story.model_validate(data)
            except pydantic.ValidationError as e:
                raise EditInvalid(field_errors(e)) from e

        # Every new file is staged before anything moves, and new files land before old ones are set aside, so a
        # failure part-way never leaves the story with neither a topic nor a script.
        staged: list[tuple[Path, Path]] = []
        try:
            if write_script:
                staged.append((_stage(cur.script_path, new["script"].encode("utf-8")), cur.script_path))
            if write_brief:
                staged.append((_stage(cur.brief_path, (new["topic"].rstrip("\n") + "\n").encode("utf-8")),
                               cur.brief_path))
        except BaseException:
            for tmp, _ in staged:
                tmp.unlink(missing_ok=True)
            raise
        notes: list[str] = []
        if boarded and "script" in [("script" if p == cur.script_path else "topic") for _, p in staged]:
            notes.append("Run Storyboard to apply it — unchanged pictures and lines are kept")
        if boarded and "style" in changed:
            notes.append("style is part of every picture prompt — all pictures will be redrawn")
        for tmp, path in staged:
            os.replace(tmp, path)
            changed.append("script" if path == cur.script_path else "topic")
        if set_aside_brief:
            aside = _aside_name(cur.brief_path)
            os.replace(cur.brief_path, aside)
            changed.append("topic")
            notes.append(f"the topic was set aside as {aside.name} — this story is now made from your script")
        if set_aside_script:
            aside = _aside_name(cur.script_path)
            os.replace(cur.script_path, aside)
            changed.append("script")
            notes.append(f"script.md was set aside as {aside.name} — run Write to write the script from the topic")
        if any(k not in ("topic", "script") for k in changed):
            write_mapping(cur.story_path, data)
    return {"detail": inputs_view(root, busy=busy()), "changed": [k for k in _ORDER if k in changed], "notes": notes}
