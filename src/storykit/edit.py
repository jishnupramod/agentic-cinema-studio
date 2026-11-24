"""In-place edits of a story's beats, cast, settings and music and sound plans: check, lock, re-read, patch,
validate, write atomically. Picks, takes, sheets and images are never written; freshness is derived on read,
and each edit reports which approved results it made stale (or fresh again)."""
from __future__ import annotations

import copy
from pathlib import Path
from typing import Callable

import pydantic

from filmkit.editcore import (EditBroken, EditInvalid, EditResult, apply_patch, check_request, effects,
                              field_errors, get_path, read_mapping, write_mapping)
from filmkit.project import file_lock

from .models import Beat, CastEntry, Story
from .music.plan import MusicCue, plan_path as music_plan_path
from .project import StoryError, StoryProject
from .report import story_status
from .sound.plan import AmbienceCue, EffectCue, SoundPlan, plan_path as sound_plan_path, plan_problems
from .voice import spoken_form

CAST_PATHS = ("name", "description")
SETTINGS_PATHS = ("style", "negative", "pronounce")
MUSIC_PATHS = ("tags", "bpm", "key")
AMBIENCE_PATHS = ("prompt", "first", "last")
EFFECT_PATHS = ("prompt", "beat", "at", "seconds")


def beat_paths(beat: Beat) -> list[str]:
    if beat.kind == "image":
        out = ["picture", "cast", "move", "overlay"]
        if not beat.lines:
            out.append("hold")
    else:
        out = ["card.title", "card.subtitle", "card.heading", "card.body"]
    for n in range(1, len(beat.lines) + 1):
        out += [f"lines.{n}.speaker", f"lines.{n}.text"]
    return out


class _NoClient:
    """story_status asks ComfyUI about memory when it has no client; an edit must never wait on the network."""

    def memory_used_gb(self):
        return None


def story_stale(project: StoryProject) -> dict[str, str]:
    st = story_status(project, client=_NoClient())
    out: dict[str, str] = {}
    for b in st.images_stale:
        out[f"{b}: image"] = "picture, cast, style or a sheet changed"
    for item in st.lines_stale:  # "b003 line 1"
        beat, _, n = item.partition(" line ")
        out[f"{beat}: line {n}"] = "text, speaker or pronunciation changed"
    for c in st.music_stale:
        out[f"{c}: music"] = "tags, bpm, key or chapter length changed"
    for c in st.sound_stale:
        out[f"{c}: sound"] = "prompt or length changed"
    return out


class _NoChange(Exception):
    pass


def _snapshot(project: StoryProject, reader: Callable[[], object]) -> dict[str, str]:
    """The stale set now. When the project will not load because the file being edited is broken, say so
    (EditBroken); any other load failure is raised as it is."""
    try:
        return story_stale(StoryProject.load(project.root))
    except StoryError:
        reader()
        raise


def _finish(project: StoryProject, before: dict[str, str], changed: list[str], notes: list[str]) -> EditResult:
    after = story_stale(StoryProject.load(project.root))
    return EditResult(changed, effects(before, after), notes)


def _board_reader(project: StoryProject) -> Callable[[], None]:
    def read() -> None:
        try:
            project.storyboard()
        except StoryError as e:
            raise EditBroken(project.storyboard_path, str(e)) from e
    return read


# --- beats ---------------------------------------------------------------------------

def _blank_none(path: str, value):
    return None if path == "overlay" and value == "" else value


def edit_beat(project: StoryProject, beat_id: str, set_: dict, expect: dict) -> EditResult:
    _board_reader(project)()
    board = project.storyboard()
    current = next((b for b in board.beats if b.id == beat_id), None) if board else None
    if current is None:
        raise StoryError(f"no beat '{beat_id}'")
    check_request(set_, expect, beat_paths(current))
    set_ = {p: _blank_none(p, v) for p, v in set_.items()}
    expect = {p: _blank_none(p, v) for p, v in expect.items()}
    before = _snapshot(project, _board_reader(project))
    cast = project.cast()
    changed: list[str] = []
    reached = False

    def fn(beat: Beat) -> None:
        nonlocal reached, changed
        reached = True
        data = beat.model_dump(mode="json")
        changed = apply_patch(data, set_, expect)
        if not changed:
            raise _NoChange
        try:
            new = Beat.model_validate(data)
        except pydantic.ValidationError as e:
            fields = field_errors(e, line_base=1)
            raise EditInvalid(_attribute(fields, set_)) from e
        bad = _beat_checks(new, set_, cast)
        if bad:
            raise EditInvalid(bad)
        for name in Beat.model_fields:
            setattr(beat, name, getattr(new, name))

    try:
        project.update_beat(beat_id, fn)
    except _NoChange:
        return EditResult([], [], [])
    except StoryError as e:
        if reached:
            raise
        _board_reader(project)()
        raise
    return _finish(project, before, changed, [])


def _attribute(fields: dict[str, str], set_: dict) -> dict[str, str]:
    """A model-level rule (no field in its location) is reported against the path that was set."""
    out: dict[str, str] = {}
    for key, msg in fields.items():
        if key in ("", "card"):
            key = next((p for p in set_ if p.startswith("card.")), next(iter(set_)))
        out.setdefault(key, msg)
    return out


def _beat_checks(beat: Beat, set_: dict, cast: dict[str, CastEntry]) -> dict[str, str]:
    bad: dict[str, str] = {}
    if "picture" in set_ and not beat.picture.strip():
        bad["picture"] = "can't be empty"
    if "hold" in set_ and (beat.hold is None or beat.hold <= 0):
        bad["hold"] = "must be greater than 0"
    if "cast" in set_:
        unknown = [c for c in beat.cast if c not in cast]
        if len(set(beat.cast)) != len(beat.cast):
            bad["cast"] = "lists a cast entry twice"
        elif unknown:
            bad["cast"] = f"unknown cast entry '{unknown[0]}'"
    for n, line in enumerate(beat.lines, 1):
        if f"lines.{n}.text" in set_ and not line.text.strip():
            bad[f"lines.{n}.text"] = "can't be empty"
        if f"lines.{n}.speaker" in set_:
            entry = cast.get(line.speaker)
            if entry is None:
                bad[f"lines.{n}.speaker"] = f"unknown cast entry '{line.speaker}'"
            elif entry.kind == "place":
                bad[f"lines.{n}.speaker"] = f"'{line.speaker}' is a place and cannot speak"
    return bad


# --- raw mappings: cast, settings, plans ---------------------------------------------

def _edit_mapping(project: StoryProject, path: Path, set_: dict, expect: dict, *,
                  find: Callable[[dict], tuple[dict, dict]], validate: Callable[[dict, dict], None],
                  notes: Callable[[list[str], dict], list[str]] = lambda changed, data: []) -> EditResult:
    """Lock `path`, re-read it, patch the target mapping `find` picks, validate and write it back. `find` returns
    (the mapping to patch, the model-normalised view of it); fields missing from the file are filled in from
    the view so that a default compares equal to what the editor saw."""
    before = _snapshot(project, lambda: read_mapping(path))
    with file_lock(path):
        data = read_mapping(path)
        target, view = find(data)
        for p in set_:
            if p not in target and view.get(p) is not None:
                target[p] = view[p]
        changed = apply_patch(target, set_, expect)
        if not changed:
            return EditResult([], [], [])
        validate(target, data)
        write_mapping(path, data)
        result_notes = notes(changed, data)
    return _finish(project, before, changed, result_notes)


def _validated(model, target: dict, prefix: str = ""):
    try:
        return model.model_validate(target)
    except pydantic.ValidationError as e:
        raise EditInvalid(field_errors(e, prefix)) from e


def _non_empty(target: dict, *paths: str) -> None:
    bad = {p: "can't be empty" for p in paths if not str(get_path(target, p) or "").strip()}
    if bad:
        raise EditInvalid(bad)


def edit_cast(project: StoryProject, cid: str, set_: dict, expect: dict) -> EditResult:
    check_request(set_, expect, CAST_PATHS)
    path = project.cast_dir(cid) / "cast.yaml"
    if not path.is_file():
        raise StoryError(f"no cast entry '{cid}'")

    def find(data: dict):
        return data, _validated(CastEntry, data).model_dump()

    def validate(target: dict, data: dict) -> None:
        _validated(CastEntry, target)
        _non_empty(target, *(p for p in set_ if p == "name"))

    def notes(changed: list[str], data: dict) -> list[str]:
        entry = _validated(CastEntry, data)
        if entry.sheet and ("name" in changed or "description" in changed):
            return [f"{entry.name}'s sheet was drawn from the old description — redraw it in Cast if it no "
                    f"longer matches"]
        return []

    return _edit_mapping(project, path, set_, expect, find=find, validate=validate, notes=notes)


def edit_voice_engine(project: StoryProject, engine: str) -> EditResult:
    """Point the story's narration at `engine` (voice.engine in story.yaml). Not exposed to the editors:
    switching engines also sets the designed voices aside, which `acs story revoice` does."""
    path = project.root / "story.yaml"

    def find(data: dict):
        voice = data.setdefault("voice", {})
        view = _validated(Story, data).voice.model_dump()
        # Unconditional: blank the key so the patch always counts as a change and the engine is written out
        # explicitly, even when it equals the default (a project then keeps it if the default moves again).
        voice["engine"] = expect["engine"] = None
        return voice, view

    expect: dict = {}
    return _edit_mapping(project, path, {"engine": engine}, expect, validate=lambda target, data: _validated(Story, data),
                         find=find)


def edit_settings(project: StoryProject, set_: dict, expect: dict) -> EditResult:
    check_request(set_, expect, SETTINGS_PATHS)
    path = project.root / "story.yaml"

    def validate(target: dict, data: dict) -> None:
        if "pronounce" in set_:
            words = target.get("pronounce")
            if not isinstance(words, dict) or any(
                    not isinstance(k, str) or not isinstance(v, str) or not k.strip() or not v.strip()
                    for k, v in words.items()):
                raise EditInvalid({"pronounce": "must map each word to its spoken form, neither empty"})
        _validated(Story, target)

    def notes(changed: list[str], data: dict) -> list[str]:
        if "pronounce" not in changed:
            return []
        old = expect.get("pronounce") or {}
        board = project.storyboard()
        texts = [ln.text for b in (board.beats if board else []) for ln in b.lines]
        return [f"'{word}' isn't in any line (spelling and capitals must match) — nothing to re-voice"
                for word, said in data["pronounce"].items()
                if old.get(word) != said and not any(spoken_form(t, {word: "\0"}) != t for t in texts)]

    return _edit_mapping(project, path, set_, expect, validate=validate, notes=notes,
                         find=lambda data: (data, _validated(Story, data).model_dump()))


def edit_music_cue(project: StoryProject, cue_id: str, set_: dict, expect: dict) -> EditResult:
    check_request(set_, expect, MUSIC_PATHS)
    path = music_plan_path(project)
    if not path.is_file():
        raise StoryError(f"no music cue '{cue_id}'")

    def find(data: dict):
        items = data.get("cues")
        raw = next((c for c in items if isinstance(c, dict) and c.get("id") == cue_id), None) \
            if isinstance(items, list) else None
        if raw is None:
            raise StoryError(f"no music cue '{cue_id}'")
        return raw, _validated(MusicCue, raw).model_dump()

    def validate(target: dict, data: dict) -> None:
        _validated(MusicCue, target)
        _non_empty(target, *(p for p in set_ if p == "tags"))

    return _edit_mapping(project, path, set_, expect, find=find, validate=validate)


def edit_sound_cue(project: StoryProject, cue_id: str, set_: dict, expect: dict) -> EditResult:
    path = sound_plan_path(project)
    if not path.is_file():
        raise StoryError(f"no sound cue '{cue_id}'")
    # The allowed paths depend on the cue's kind, which the id's letter gives.
    kind = "ambience" if cue_id.startswith("a") else "effect"
    check_request(set_, expect, AMBIENCE_PATHS if kind == "ambience" else EFFECT_PATHS)
    key, model = ("ambience", AmbienceCue) if kind == "ambience" else ("effects", EffectCue)

    def find(data: dict):
        items = data.get(key) or []
        raw = next((c for c in items if isinstance(c, dict) and c.get("id") == cue_id), None) \
            if isinstance(items, list) else None
        if raw is None:
            raise StoryError(f"no sound cue '{cue_id}'")
        return raw, _validated(model, raw).model_dump()

    def parsed(data: dict) -> SoundPlan:
        try:
            return SoundPlan.model_validate(data)
        except pydantic.ValidationError as e:
            raise EditBroken(path, "; ".join(f"{k}: {v}" for k, v in field_errors(e).items())) from e

    def problems_before(data: dict, board) -> list[str]:
        old = copy.deepcopy(data)
        cue = next(c for c in old.get(key) or [] if isinstance(c, dict) and c.get("id") == cue_id)
        for p, v in expect.items():
            cue[p] = v
        try:
            return plan_problems(SoundPlan.model_validate(old), board)
        except pydantic.ValidationError:
            return []

    def validate(target: dict, data: dict) -> None:
        board = project.storyboard()
        if board is None:
            raise StoryError("no storyboard — run acs story board")
        index = {b.id: n for n, b in enumerate(board.beats)}
        cue = _validated(model, target)
        bad: dict[str, str] = {}
        for p in ("first", "last", "beat"):
            if p in set_ and getattr(cue, p) not in index:
                bad[p] = f"unknown beat '{getattr(cue, p)}'"
        if (not bad and kind == "ambience" and ("first" in set_ or "last" in set_)
                and cue.first in index and cue.last in index and index[cue.first] > index[cue.last]):
            bad["last" if "last" in set_ else "first"] = "comes before first"
        if bad:
            raise EditInvalid(bad)
        plan = parsed(data)
        old = problems_before(data, board)
        new = [x for x in plan_problems(plan, board) if x not in old]
        if new:
            raise EditInvalid({next(iter(set_)): "; ".join(new)})

    return _edit_mapping(project, path, set_, expect, find=find, validate=validate)
