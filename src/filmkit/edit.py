"""In-place edits of a film's shots, bible and sound plan: check, lock, re-read, patch, validate, write
atomically. Approvals, picks, status, takes, sheets and an effect's `video` are never written; freshness is
derived on read, and each edit reports which approved results it made stale (or fresh again)."""
from __future__ import annotations

import copy
from pathlib import Path
from typing import Callable

import pydantic

from .audio.lines import LineProblem, shot_line
from .editcore import (EditBroken, EditInvalid, EditResult, apply_patch, check_request, effects, field_errors,
                       get_path, read_mapping, write_mapping)
from .freshness import stale_set
from .models import Character, Film, Location, Shot, Style
from .project import Project, ProjectError, _read_shots, file_lock, rewrite_shots
from .sheets import Subject, read_approval
from .sound.plan import AmbienceCue, EffectCue, SoundPlan, plan_path, plan_problems

SHOT_PATHS = ("action", "camera", "duration", "dialogue", "characters", "location")
CHARACTER_PATHS = ("description", "tokens")
LOCATION_PATHS = ("tokens",)
STYLE_PATHS = ("preamble", "negative", "reminder")
AMBIENCE_PATHS = ("prompt", "first", "last")
EFFECT_PATHS = ("prompt", "shot", "at", "seconds")


def film_stale(project: Project) -> dict[str, str]:
    """Every stale approval ("<shot id>: <kind>") plus every sound cue whose take no longer matches its cue."""
    from .sound.plan import load_plan
    from .sound.takes import cue_state
    out = stale_set(project)
    if not project.film.sound.enabled:
        return out
    try:
        plan = load_plan(project)
    except ProjectError:
        return out
    for cue in plan.cues() if plan else []:
        try:
            state = cue_state(project, cue)
        except ProjectError:
            continue
        if state == "stale":
            out[f"{cue.id}: sound"] = "prompt or length changed"
    return out


class _NoChange(Exception):
    pass


def _snapshot(project: Project, reader: Callable[[], object]) -> dict[str, str]:
    """The stale set now. When the project will not load because the file being edited is broken, say so
    (EditBroken); any other load failure is raised as it is."""
    try:
        return film_stale(Project.load(project.root))
    except ProjectError:
        reader()
        raise


def _finish(project: Project, before: dict[str, str], changed: list[str], notes: list[str]) -> EditResult:
    after = film_stale(Project.load(project.root))
    return EditResult(changed, effects(before, after), notes)


# --- shots ---------------------------------------------------------------------------

def _shot_checks(project: Project, shot: Shot) -> dict[str, str]:
    bad: dict[str, str] = {}
    if not shot.action.strip():
        bad["action"] = "can't be empty"
    if shot.duration > 60:
        bad["duration"] = "must be at most 60"
    unknown = [c for c in shot.characters if c not in project.characters]
    if len(set(shot.characters)) != len(shot.characters):
        bad["characters"] = "lists a character twice"
    elif unknown:
        bad["characters"] = f"unknown character '{unknown[0]}'"
    if shot.location is not None and shot.location not in project.locations:
        bad["location"] = f"unknown location '{shot.location}'"
    if shot.dialogue is not None:
        try:
            shot_line(Project(project.root, project.film, project.style, project.characters, project.locations,
                              [shot]), shot)
        except LineProblem as e:
            bad["dialogue"] = e.message
    return bad


def _check_shots_file(root: Path) -> None:
    try:
        _read_shots(root)
    except ProjectError as e:
        raise EditBroken(root / "shots.yaml", str(e)) from e


def edit_shot(project: Project, shot_id: str, set_: dict, expect: dict) -> EditResult:
    check_request(set_, expect, SHOT_PATHS)
    set_ = {p: (None if p in ("dialogue", "location") and v == "" else v) for p, v in set_.items()}
    before = _snapshot(project, lambda: _check_shots_file(project.root))
    changed: list[str] = []
    reached = False

    def fn(shots: list[Shot]) -> list[Shot]:
        nonlocal reached, changed
        reached = True
        index = next((n for n, s in enumerate(shots) if s.id == shot_id), None)
        if index is None:
            raise ProjectError(f"unknown shot '{shot_id}'")
        data = shots[index].model_dump(mode="json")
        changed = apply_patch(data, set_, {p: (None if p in ("dialogue", "location") and v == "" else v)
                                           for p, v in expect.items()})
        if not changed:
            raise _NoChange
        try:
            shot = Shot.model_validate(data)
        except pydantic.ValidationError as e:
            raise EditInvalid(field_errors(e)) from e
        bad = _shot_checks(project, shot)
        if bad:
            raise EditInvalid(bad)
        shots[index] = shot
        return shots

    try:
        rewrite_shots(project.root, fn)
    except _NoChange:
        return EditResult([], [], [])
    except ProjectError as e:
        if reached:
            raise
        raise EditBroken(project.root / "shots.yaml", str(e)) from e
    return _finish(project, before, changed, [])


# --- raw mappings: bible and sound ---------------------------------------------------

def _edit_mapping(project: Project, path: Path, set_: dict, expect: dict, *,
                  find: Callable[[dict], tuple[dict, dict]], validate: Callable[[dict, dict], None],
                  notes: Callable[[list[str]], list[str]] = lambda changed: []) -> EditResult:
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
    return _finish(project, before, changed, notes(changed))


def _validated(model, target: dict, prefix: str = ""):
    try:
        return model.model_validate(target)
    except pydantic.ValidationError as e:
        raise EditInvalid(field_errors(e, prefix)) from e


def _non_empty(target: dict, *paths: str) -> None:
    bad = {p: "can't be empty" for p in paths if not str(get_path(target, p) or "").strip()}
    if bad:
        raise EditInvalid(bad)


def _bible_file(project: Project, kind: str, sid: str) -> Path:
    sub, fname = ("characters", "character.yaml") if kind == "character" else ("locations", "location.yaml")
    path = project.root / "bible" / sub / sid / fname
    if sid not in (project.characters if kind == "character" else project.locations) and not path.is_file():
        raise ProjectError(f"unknown {kind} '{sid}'")
    return path


def _redraw_note(project: Project, kind: str, sid: str, name: str, changed: list[str]) -> list[str]:
    out = []
    if "tokens" in changed and read_approval(project, Subject(kind, sid)) is not None:
        out.append(f"{name}'s reference sheet was drawn from the old tokens — redraw it in Cast if it no "
                   f"longer matches")
    return out


def _edit_subject(project: Project, kind: str, sid: str, model, allowed, set_: dict, expect: dict) -> EditResult:
    check_request(set_, expect, allowed)
    path = _bible_file(project, kind, sid)

    def find(data: dict):
        return data, _validated(model, data).model_dump()

    def validate(target: dict, data: dict) -> None:
        _validated(model, target)
        _non_empty(target, *(p for p in set_ if p == "tokens"))

    def notes(changed: list[str]) -> list[str]:
        name = _validated(model, read_mapping(path)).name
        out = _redraw_note(project, kind, sid, name, changed)
        if kind == "character" and "description" in changed:
            out.append(f"{name}'s description feeds voice drafting and sheet picking; nothing is redone")
        return out

    return _edit_mapping(project, path, set_, expect, find=find, validate=validate, notes=notes)


def edit_character(project: Project, cid: str, set_: dict, expect: dict) -> EditResult:
    return _edit_subject(project, "character", cid, Character, CHARACTER_PATHS, set_, expect)


def edit_location(project: Project, lid: str, set_: dict, expect: dict) -> EditResult:
    return _edit_subject(project, "location", lid, Location, LOCATION_PATHS, set_, expect)


def edit_style(project: Project, set_: dict, expect: dict) -> EditResult:
    check_request(set_, expect, STYLE_PATHS)
    path = project.root / "bible/style/style.yaml"

    def validate(target: dict, data: dict) -> None:
        _validated(Style, target)
        _non_empty(target, *(p for p in set_ if p == "preamble"))

    return _edit_mapping(project, path, set_, expect, validate=validate,
                         find=lambda data: (data, _validated(Style, data).model_dump()))


def edit_voice_engine(project: Project, engine: str) -> EditResult:
    """Point the film's dialogue at `engine` (audio.engine in film.yaml). Not exposed to the editors:
    switching engines also sets the designed voices aside, which `acs film voices revoice` does."""
    path = project.root / "film.yaml"

    def find(data: dict):
        audio = data.setdefault("audio", {})
        view = _validated(Film, data).audio.model_dump()
        # Unconditional: blank the key so the patch always counts as a change and the engine is written out
        # explicitly, even when it equals the default (a project then keeps it if the default moves again).
        audio["engine"] = expect["engine"] = None
        return audio, view

    expect: dict = {}
    return _edit_mapping(project, path, {"engine": engine}, expect, validate=lambda target, data: _validated(Film, data),
                         find=find)


# --- sound ---------------------------------------------------------------------------

def edit_sound_cue(project: Project, cue_id: str, set_: dict, expect: dict) -> EditResult:
    path = plan_path(project)
    if not path.is_file():
        raise ProjectError(f"unknown sound cue '{cue_id}'")
    # The allowed paths depend on the cue's kind, which is only known once the file is read.
    kind = "ambience" if cue_id.startswith("a") else "effect"
    check_request(set_, expect, AMBIENCE_PATHS if kind == "ambience" else EFFECT_PATHS)
    key, model = ("ambience", AmbienceCue) if kind == "ambience" else ("effects", EffectCue)

    def find(data: dict):
        items = data.get(key) or []
        raw = next((c for c in items if isinstance(c, dict) and c.get("id") == cue_id), None) \
            if isinstance(items, list) else None
        if raw is None:
            raise ProjectError(f"unknown sound cue '{cue_id}'")
        return raw, _validated(model, raw).model_dump()

    index = {s.id: n for n, s in enumerate(project.shots)}

    def parsed(data: dict) -> SoundPlan:
        try:
            return SoundPlan.model_validate(data)
        except pydantic.ValidationError as e:
            raise EditBroken(path, "; ".join(f"{k}: {v}" for k, v in field_errors(e).items())) from e

    def problems_before(data: dict) -> list[str]:
        old = copy.deepcopy(data)
        cue = next(c for c in old.get(key) or [] if isinstance(c, dict) and c.get("id") == cue_id)
        for p, v in expect.items():
            cue[p] = v
        try:
            return plan_problems(SoundPlan.model_validate(old), project)
        except pydantic.ValidationError:
            return []

    def validate(target: dict, data: dict) -> None:
        cue = _validated(model, target)
        bad: dict[str, str] = {}
        for p in ("first", "last", "shot"):
            if p in set_ and getattr(cue, p) not in index:
                bad[p] = f"unknown shot '{getattr(cue, p)}'"
        if (not bad and kind == "ambience" and ("first" in set_ or "last" in set_)
                and cue.first in index and cue.last in index and index[cue.first] > index[cue.last]):
            bad["last"] = "comes before first"
        if bad:
            raise EditInvalid(bad)
        plan = parsed(data)
        old = problems_before(data)
        new = [x for x in plan_problems(plan, project) if x not in old]
        if new:
            raise EditInvalid({next(iter(set_)): "; ".join(new)})

    return _edit_mapping(project, path, set_, expect, find=find, validate=validate)
