"""The assembler: the only code that turns a checked breakdown draft into
`shots.yaml` and bible text stubs.

`assemble()` owns the safety rules that protect a filmmaker's work: it never
overwrites an existing shot list on a whole-film run, never removes or changes
a shot that has takes or has moved past `planned`, and never opens an existing
bible file for writing. Nothing here calls an LLM or imports `filmkit.brain`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import TypeVar

import yaml

from ..models import Character, Location, Shot, Status, Style
from ..project import (
    ProjectError,
    _read_shots,
    _TAKE_SIDECAR_RE,
    atomic_write_text,
    read_bible,
    rewrite_shots,
)
from .draft import CharacterDraft, LocationDraft, Outline, ShotDraft, StyleDraft

_SHOT_NUM_RE = re.compile(r"_sh(\d+)$")
_HasId = TypeVar("_HasId", CharacterDraft, LocationDraft)


@dataclass
class AssembleResult:
    written: list[str]          # new shot ids, in order
    kept: list[str]             # shot ids of the redone scene that were left alone (scene redo only)
    removed: list[str]          # planned, take-less shots that were replaced (scene redo only)
    new_characters: list[str]
    new_locations: list[str]
    style_written: bool


# --- bible paths (never written to unless absent) -------------------------


def _character_path(root: Path, cid: str) -> Path:
    return root / "bible" / "characters" / cid / "character.yaml"


def _location_path(root: Path, lid: str) -> Path:
    return root / "bible" / "locations" / lid / "location.yaml"


def _style_path(root: Path) -> Path:
    return root / "bible" / "style" / "style.yaml"


def _write_bible_stubs(
    root: Path,
    char_stubs: list[CharacterDraft],
    loc_stubs: list[LocationDraft],
    write_style: bool,
    style: StyleDraft | None,
) -> None:
    for c in char_stubs:
        cdir = root / "bible" / "characters" / c.id
        atomic_write_text(
            cdir / "character.yaml",
            yaml.safe_dump(
                Character(name=c.name, description=c.description, tokens=c.tokens).model_dump(mode="json"),
                sort_keys=False,
                allow_unicode=True,
            ),
        )
        (cdir / "refs").mkdir(parents=True, exist_ok=True)
    for loc in loc_stubs:
        ldir = root / "bible" / "locations" / loc.id
        atomic_write_text(
            ldir / "location.yaml",
            yaml.safe_dump(
                Location(name=loc.name, tokens=loc.tokens).model_dump(mode="json"),
                sort_keys=False,
                allow_unicode=True,
            ),
        )
        (ldir / "refs").mkdir(parents=True, exist_ok=True)
    if write_style and style is not None:
        atomic_write_text(
            _style_path(root),
            yaml.safe_dump(
                Style(preamble=style.preamble, negative="", reminder=style.reminder).model_dump(mode="json"),
                sort_keys=False,
                allow_unicode=True,
            ),
        )


def _dedupe_by_id(items: list[_HasId]) -> list[_HasId]:
    """Keep only the first draft for each id. An outline that (accidentally) lists the
    same character/location id twice must still write and report its stub only once."""
    seen: set[str] = set()
    result: list[_HasId] = []
    for item in items:
        if item.id in seen:
            continue
        seen.add(item.id)
        result.append(item)
    return result


def _has_take_sidecar(root: Path, shot_id: str) -> bool:
    for kind in ("keyframe", "video"):
        d = root / "takes" / shot_id / kind
        if not d.is_dir():
            continue
        for f in d.iterdir():
            if f.is_file() and _TAKE_SIDECAR_RE.match(f.name):
                return True
    return False


def _is_protected(root: Path, shot: Shot) -> bool:
    return shot.status != Status.planned or _has_take_sidecar(root, shot.id)


def _shot_number(shot_id: str) -> int:
    m = _SHOT_NUM_RE.search(shot_id)
    return int(m.group(1)) if m else 0


def _make_shot(scene_id: str, n: int, draft: ShotDraft) -> Shot:
    return Shot(
        id=f"{scene_id}_sh{n:02d}",
        scene=scene_id,
        duration=draft.duration,
        characters=list(draft.characters),
        location=draft.location,
        action=draft.action,
        camera=draft.camera,
        dialogue=draft.dialogue,
        start_from=draft.start_from,
        end_frame=draft.end_frame,
        status=Status.planned,
    )


def _duplicate_ids(shots: list[Shot]) -> list[str]:
    """Every id that appears more than once in `shots`, in first-seen order."""
    seen: set[str] = set()
    dupes: list[str] = []
    for s in shots:
        if s.id in seen and s.id not in dupes:
            dupes.append(s.id)
        seen.add(s.id)
    return dupes


def _raise_if_duplicate_ids(shots: list[Shot], message: str) -> None:
    dupes = _duplicate_ids(shots)
    if dupes:
        raise ProjectError(f"{message}: {', '.join(dupes)}")


def check_can_write(root: Path, only_scene: str | None = None) -> None:
    """Raise `ProjectError` if a breakdown run for `only_scene` (None = the whole film)
    could not be written to the live shots.yaml. A malformed file (`_read_shots` raises
    `ProjectError`) or one with duplicate shot ids is refused for both a whole-film run
    and a scene redo; a non-empty file is refused only for a whole-film run.

    It is an unlocked read, so `run_breakdown` can call it before spending a drafter
    call and `assemble` can call it again before anything (bible stubs included) is
    written. The authoritative read-modify-write, and its own re-check of both of
    these, always happens once more under the lock, inside `rewrite_shots`."""
    current = _read_shots(root)
    _raise_if_duplicate_ids(current, "shots.yaml has duplicate shot id(s)")
    if only_scene is None and current:
        raise ProjectError(
            f"shots.yaml already has {len(current)} shot(s); use --scene sNN to re-draft one scene"
        )


def _reset_leading_previous_shot(shots: list[Shot], new_ids: set[str]) -> list[Shot]:
    """A new shot that ends up first in the whole list can never start_from
    previous_shot (there is nothing before it) — reset it to keyframe."""
    if shots and shots[0].id in new_ids and shots[0].start_from == "previous_shot":
        shots = list(shots)
        shots[0] = shots[0].model_copy(update={"start_from": "keyframe"})
    return shots


def _validate_references(
    scoped: list[tuple[str, ShotDraft]],
    allowed_characters: set[str],
    allowed_locations: set[str],
) -> None:
    undefined: set[str] = set()
    for _scene_id, draft in scoped:
        undefined.update(c for c in draft.characters if c not in allowed_characters)
        if draft.location is not None and draft.location not in allowed_locations:
            undefined.add(draft.location)
    if undefined:
        raise ProjectError(
            f"shots reference undefined characters or locations: {', '.join(sorted(undefined))}"
        )


def _plan_whole(
    outline: Outline, shots_by_scene: dict[str, list[ShotDraft]]
) -> tuple[list[Shot], list[str]]:
    new_shots: list[Shot] = []
    for scene in outline.scenes:
        for n, draft in enumerate(shots_by_scene.get(scene.id, []), start=1):
            new_shots.append(_make_shot(scene.id, n, draft))
    _raise_if_duplicate_ids(new_shots, "assembled shot list has duplicate shot id(s)")
    new_shots = _reset_leading_previous_shot(new_shots, {s.id for s in new_shots})
    return new_shots, [s.id for s in new_shots]


def _plan_scene(
    root: Path, current: list[Shot], only_scene: str, drafts: list[ShotDraft]
) -> tuple[list[Shot], list[str], list[str], list[str]]:
    # Positional throughout, never id-keyed: `current` is guarded against duplicate ids
    # before this function is ever called (see `_rewrite` in assemble()), but the
    # protection/insertion logic here makes no such assumption of its own — a shot's
    # identity is its position in the list, not its (possibly repeated) id.
    keep_flags: list[bool] = []       # one per position in `current`
    scene_positions: list[int] = []   # positions of the redone scene's own shots
    for i, s in enumerate(current):
        if s.scene != only_scene:
            keep_flags.append(True)
            continue
        scene_positions.append(i)
        keep_flags.append(_is_protected(root, s))

    # Replacing a shot that a protected shot continues straight out of would leave that
    # protected shot starting from something else entirely, so it is kept as well.
    for i in scene_positions:
        follower = i + 1
        if keep_flags[i] or follower >= len(current):
            continue
        if current[follower].start_from == "previous_shot" and _is_protected(root, current[follower]):
            keep_flags[i] = True

    scene_shots = [current[i] for i in scene_positions]
    kept_ids = [current[i].id for i in scene_positions if keep_flags[i]]
    removed_ids = [current[i].id for i in scene_positions if not keep_flags[i]]

    start_n = max((_shot_number(s.id) for s in scene_shots), default=0) + 1
    new_shots = [_make_shot(only_scene, start_n + i, d) for i, d in enumerate(drafts)]

    filtered = [s for s, keep in zip(current, keep_flags) if keep]

    if kept_ids:
        # right after the last kept shot of the scene — every only_scene entry still in
        # `filtered` was kept by construction, so this positional scan (matched by
        # .scene, not .id) is correct even if some id repeats elsewhere.
        insert_at = max(i for i, s in enumerate(filtered) if s.scene == only_scene) + 1
    elif scene_shots:
        # the scene had shots, but none were kept: reinsert where that block used to
        # start. Nothing before the scene's first position in `current` was removed,
        # so that index equals its position in `filtered`.
        insert_at = scene_positions[0]
    else:
        # the scene has no shots at all: before the first shot of the next scene id in
        # sort order, else appended at the end
        insert_at = len(filtered)
        for i, s in enumerate(filtered):
            if s.scene > only_scene:
                insert_at = i
                break

    new_list = filtered[:insert_at] + new_shots + filtered[insert_at:]
    _raise_if_duplicate_ids(new_list, "assembled shot list has duplicate shot id(s)")
    new_list = _reset_leading_previous_shot(new_list, {s.id for s in new_shots})

    # A new shot leading the list was just reset; a kept one cannot be, so a redo that
    # would leave the film opening on a continuation shot is refused instead.
    if new_list and new_list[0].start_from == "previous_shot":
        raise ProjectError(
            f"shot {new_list[0].id} would be the first shot in shots.yaml but starts from "
            "the previous shot; give it a keyframe start before re-drafting this scene"
        )

    return new_list, [s.id for s in new_shots], kept_ids, removed_ids


def assemble(
    root: Path,
    outline: Outline,
    shots_by_scene: dict[str, list[ShotDraft]],
    only_scene: str | None = None,
) -> AssembleResult:
    root = Path(root)

    if only_scene is not None:
        if only_scene not in shots_by_scene:
            raise ProjectError(f"scene {only_scene!r} is not in this draft")
        if not shots_by_scene[only_scene]:
            raise ProjectError(f"scene {only_scene!r} has no shots in this draft")
    else:
        empty_scenes = [scene.id for scene in outline.scenes if not shots_by_scene.get(scene.id)]
        if empty_scenes:
            raise ProjectError(f"scene(s) with no shots: {', '.join(empty_scenes)}")

    _, bible_characters, bible_locations = read_bible(root)

    characters = _dedupe_by_id(outline.characters)
    locations = _dedupe_by_id(outline.locations)
    char_stubs = [c for c in characters if not _character_path(root, c.id).exists()]
    loc_stubs = [loc for loc in locations if not _location_path(root, loc.id).exists()]
    write_style = outline.style is not None and not _style_path(root).exists()

    allowed_characters = set(bible_characters) | {c.id for c in char_stubs}
    allowed_locations = set(bible_locations) | {loc.id for loc in loc_stubs}

    if only_scene is None:
        scoped = [(scene.id, d) for scene in outline.scenes for d in shots_by_scene.get(scene.id, [])]
    else:
        scoped = [(only_scene, d) for d in shots_by_scene[only_scene]]

    _validate_references(scoped, allowed_characters, allowed_locations)

    # Cheap, unlocked pre-check of the live shots.yaml — for both a whole-film run and a
    # scene redo — so nothing (bible stubs included) is written before a refusal. The
    # authoritative check happens again, under the lock, inside rewrite_shots.
    check_can_write(root, only_scene)

    whole_plan: tuple[list[Shot], list[str]] | None = None
    if only_scene is None:
        whole_plan = _plan_whole(outline, shots_by_scene)

    _write_bible_stubs(root, char_stubs, loc_stubs, write_style, outline.style)

    outcome: dict[str, list[str]] = {}

    def _rewrite(current_shots: list[Shot]) -> list[Shot]:
        # A corrupt shots.yaml (duplicate ids) is refused outright, never repaired —
        # this also protects the scene-redo protection logic below, which relies on
        # each shot's position, not its id, being meaningful.
        _raise_if_duplicate_ids(current_shots, "shots.yaml has duplicate shot id(s)")

        if only_scene is None:
            if current_shots:
                raise ProjectError(
                    f"shots.yaml already has {len(current_shots)} shot(s); "
                    "use --scene sNN to re-draft one scene"
                )
            if whole_plan is None:
                raise ProjectError("internal error: whole-film plan was not computed")
            new_shots, written = whole_plan
            outcome["written"], outcome["kept"], outcome["removed"] = written, [], []
            return new_shots

        new_list, written, kept, removed = _plan_scene(root, current_shots, only_scene, shots_by_scene[only_scene])
        outcome["written"], outcome["kept"], outcome["removed"] = written, kept, removed
        return new_list

    rewrite_shots(root, _rewrite)

    return AssembleResult(
        written=outcome["written"],
        kept=outcome["kept"],
        removed=outcome["removed"],
        new_characters=[c.id for c in char_stubs],
        new_locations=[loc.id for loc in loc_stubs],
        style_written=write_style,
    )
