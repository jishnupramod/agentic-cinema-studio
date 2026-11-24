"""`run_breakdown`: reads a project's `script.md`, asks a `Drafter` for scenes
and shots, polices the draft with `check_outline` / `check_shots` /
`split_whole`, saves drafts under `<root>/brain/breakdown/` so a run can
resume, and hands a fully checked draft to `assemble` -- the only code
allowed to write `shots.yaml` and bible stubs. Nothing here calls an LLM or
imports `filmkit.brain`.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Literal

from pydantic import ValidationError

from ..models import Film
from ..project import ProjectError, atomic_write_text, read_bible
from ..scaffold import SCRIPT_PLACEHOLDER
from .assemble import AssembleResult, assemble, check_can_write
from .draft import (
    DraftContext,
    Drafter,
    DrafterError,
    DraftProblem,
    Outline,
    SceneDraft,
    ShotDraft,
    check_outline,
    check_shots,
    split_whole,
)

_AUTO_WORD_THRESHOLD = 600


@dataclass
class SceneResult:
    scene: SceneDraft
    shots: list[ShotDraft]
    status: Literal["drafted", "reused", "failed"]
    reason: str = ""


@dataclass
class BreakdownResult:
    mode: str
    pace: str
    outline: Outline | None
    scenes: list[SceneResult]
    assembled: AssembleResult | None
    warnings: list[str]
    stopped: str | None = None

    @property
    def ok(self) -> bool:
        return self.assembled is not None


def resolve_mode(mode: str, script: str) -> str:
    """"auto" -> "single" under 600 words, else "scenes"; any other mode as-is."""
    if mode != "auto":
        return mode
    return "single" if len(script.split()) < _AUTO_WORD_THRESHOLD else "scenes"


def read_script(root: Path) -> str:
    """Read `<root>/script.md`; raise `ProjectError` if missing, blank, or the
    untouched `acs film init` placeholder."""
    path = Path(root) / "script.md"
    if not path.exists():
        raise ProjectError(f"missing file: {path}")
    text = path.read_text()
    stripped = text.strip()
    if not stripped:
        raise ProjectError(f"{path} is blank; write your screenplay first")
    lines = stripped.splitlines()
    body = "\n".join(lines[1:]).strip() if lines[0].lstrip().startswith("#") else stripped
    if body == SCRIPT_PLACEHOLDER:
        raise ProjectError(f"{path} still has the placeholder script; write your screenplay first")
    return text


# --- saved-draft storage ---
def _brain_dir(root: Path) -> Path:
    return root / "brain" / "breakdown"

def _outline_file(root: Path) -> Path:
    return _brain_dir(root) / "outline.json"

def _scene_file(root: Path, scene_id: str) -> Path:
    return _brain_dir(root) / "scenes" / f"{scene_id}.json"

def _read_json(path: Path) -> dict | None:
    """The file's parsed JSON object, or None if it is missing, unreadable, not
    valid JSON, or not a JSON object -- callers treat all of these as "no saved
    draft" rather than letting a corrupt file crash the run."""
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _save_outline(root: Path, script_hash: str, pace: str, outline: Outline, warnings: list[str]) -> None:
    atomic_write_text(
        _outline_file(root),
        json.dumps(
            {
                "script_hash": script_hash,
                "pace": pace,
                "outline": outline.model_dump(mode="json"),
                "warnings": warnings,
            },
            indent=2,
        ),
    )


def _save_scene(root: Path, scene_id: str, scene_hash: str, pace: str, shots: list[ShotDraft]) -> None:
    atomic_write_text(
        _scene_file(root, scene_id),
        json.dumps(
            {"scene_hash": scene_hash, "pace": pace, "shots": [s.model_dump(mode="json") for s in shots]},
            indent=2,
        ),
    )


def _load_saved_outline(root: Path) -> tuple[str, Outline, list[str]] | None:
    """The saved `(script_hash, outline, coverage warnings)`, whatever script it was
    drafted from, or None when there is no readable saved outline; any schema
    mismatch counts as "no saved draft"."""
    cached = _read_json(_outline_file(root))
    if cached is None:
        return None
    script_hash = cached.get("script_hash")
    if not isinstance(script_hash, str):
        return None
    try:
        outline = Outline.model_validate(cached["outline"])
    except (KeyError, TypeError, ValidationError):
        return None
    warnings = cached.get("warnings", [])
    return script_hash, outline, (warnings if isinstance(warnings, list) else [])


def _load_cached_outline(root: Path, script_hash: str) -> tuple[Outline, list[str]] | None:
    """The saved outline and its coverage warnings, only when its `script_hash`
    still matches (pace deliberately does not affect outline reuse)."""
    saved = _load_saved_outline(root)
    if saved is None or saved[0] != script_hash:
        return None
    return saved[1], saved[2]


def _saved_scene_shots_if_current(
    root: Path, ctx: DraftContext, outline: Outline, scene: SceneDraft
) -> list[ShotDraft] | None:
    """The saved shots for `scene`, re-checked against the current context, only
    when both `scene_hash` and `pace` still match. Re-running `check_shots`
    means a saved draft that no longer satisfies today's limits or bible (e.g.
    after `max_shot_s` was tightened, or a bible entry removed) is never reused
    as-is: any `DraftProblem`, malformed JSON, or schema mismatch here makes
    the saved draft count as not current, so the scene is re-asked normally."""
    cached = _read_json(_scene_file(root, scene.id))
    if cached is None:
        return None
    if cached.get("scene_hash") != ctx.scene_hash(scene) or cached.get("pace") != ctx.pace:
        return None
    try:
        raw_shots = [ShotDraft.model_validate(s) for s in cached["shots"]]
        return check_shots(raw_shots, scene, outline, ctx)
    except (KeyError, TypeError, ValidationError, DraftProblem):
        return None


# --- outline / scene resolution ---
def _normalized_heading(heading: str) -> str:
    return " ".join(heading.split()).casefold()


def _scene_listing(outline: Outline) -> str:
    return "; ".join(
        f"{s.id} — {s.heading}" if s.heading else f"{s.id} — (no heading)" for s in outline.scenes
    )


def _keeps_scene_ids(saved: Outline, new: Outline, scene_id: str) -> bool:
    """True when drafting `scene_id` against `new` cannot change what the scene ids
    already in `shots.yaml` mean: both outlines break the script into the same number
    of scenes, and `scene_id` sits at the same position in both, under the same
    heading (whitespace and case ignored, so two empty headings are equal)."""
    if len(saved.scenes) != len(new.scenes):
        return False
    index = next((i for i, s in enumerate(saved.scenes) if s.id == scene_id), None)
    if index is None:
        return False
    was, now = saved.scenes[index], new.scenes[index]
    return now.id == scene_id and _normalized_heading(now.heading) == _normalized_heading(was.heading)


def _draft_outline(
    root: Path, ctx: DraftContext, drafter: Drafter, script_hash: str
) -> tuple[Outline, list[str]]:
    cleaned, warnings = check_outline(drafter.outline(ctx), ctx)
    _save_outline(root, script_hash, ctx.pace, cleaned, warnings)
    return cleaned, warnings


def _resolve_outline_for_scene(
    root: Path,
    ctx: DraftContext,
    drafter: Drafter,
    script_hash: str,
    only_scene: str,
    accept_outline: bool,
) -> tuple[Outline, list[str]]:
    """The outline a `--scene` redo works from. A redo must leave the scene ids in
    `shots.yaml` meaning what they meant, so the saved outline is used as-is while it
    matches the script (`force` never re-asks it). Once the script has changed, a new
    outline is drafted and compared with the saved one: adopted when it keeps the
    target scene where it was, refused otherwise -- unless `accept_outline` says the
    filmmaker has read the difference and takes it on."""
    saved = _load_saved_outline(root)
    if saved is None:
        return _draft_outline(root, ctx, drafter, script_hash)
    saved_hash, saved_outline, saved_warnings = saved
    if saved_hash == script_hash:
        return saved_outline, saved_warnings

    cleaned, warnings = check_outline(drafter.outline(ctx), ctx)
    change = f"saved {_scene_listing(saved_outline)} -> new {_scene_listing(cleaned)}"
    if _keeps_scene_ids(saved_outline, cleaned, only_scene):
        _save_outline(root, script_hash, ctx.pace, cleaned, warnings)
        return cleaned, warnings
    if not accept_outline:
        raise ProjectError(
            f"the script now breaks into different scenes, so re-drafting {only_scene} "
            "would leave the scene ids in shots.yaml naming different scenes.\n"
            f"{change}\n"
            "Re-run with --accept-outline to draft against the new outline anyway."
        )
    _save_outline(root, script_hash, ctx.pace, cleaned, warnings)
    return cleaned, warnings + [f"outline changed: {change}"]


def _resolve_outline(
    root: Path,
    ctx: DraftContext,
    drafter: Drafter,
    force: bool,
    only_scene: str | None,
    accept_outline: bool,
) -> tuple[Outline, list[str]]:
    """For a whole-film run: reused from `outline.json` when its `script_hash` matches
    and `force` is not set, else freshly drafted, checked and saved (coverage warnings
    saved alongside it, so a resumed run reports the same ones). For a `--scene` redo:
    see `_resolve_outline_for_scene`."""
    script_hash = ctx.script_hash()
    if only_scene is not None:
        return _resolve_outline_for_scene(root, ctx, drafter, script_hash, only_scene, accept_outline)
    if not force:
        cached = _load_cached_outline(root, script_hash)
        if cached is not None:
            return cached
    return _draft_outline(root, ctx, drafter, script_hash)


def _resolve_whole(
    root: Path, ctx: DraftContext, drafter: Drafter, how: str
) -> tuple[Outline, dict[str, list[ShotDraft]], list[str]]:
    """One `drafter.whole` call, split and checked scene by scene. Any
    `DraftProblem` fails the whole run (no partial repair, nothing saved);
    its message says which scene."""
    draft = drafter.whole(ctx, how=how)
    outline, raw_shots_by_scene, warnings = split_whole(draft, ctx)

    shots_by_scene: dict[str, list[ShotDraft]] = {}
    for scene in outline.scenes:
        try:
            shots_by_scene[scene.id] = check_shots(raw_shots_by_scene.get(scene.id, []), scene, outline, ctx)
        except DraftProblem as problem:
            prefix = f"scene {scene.id}"
            message = problem.message if problem.message.startswith(prefix) else f"{prefix}: {problem.message}"
            raise DraftProblem(message, undefined=problem.undefined) from problem

    _save_outline(root, ctx.script_hash(), ctx.pace, outline, warnings)
    for scene in outline.scenes:
        _save_scene(root, scene.id, ctx.scene_hash(scene), ctx.pace, shots_by_scene[scene.id])
    return outline, shots_by_scene, warnings


def _draft_scene(
    drafter: Drafter,
    ctx: DraftContext,
    outline: Outline,
    scene: SceneDraft,
    previous: ShotDraft | None,
    how: str,
    undefined: list[str] | None = None,
) -> list[ShotDraft]:
    raw = drafter.scene_shots(ctx, outline, scene, previous, how=how, undefined=undefined)
    return check_shots(raw, scene, outline, ctx)


def _draft_with_one_repair(
    drafter: Drafter,
    ctx: DraftContext,
    outline: Outline,
    scene: SceneDraft,
    previous: ShotDraft | None,
    how: str,
) -> list[ShotDraft]:
    """Draft a scene's shots, retrying exactly once -- naming the undefined
    ids -- when the first attempt raises a `DraftProblem` that names some.
    Any other exception (a `DraftProblem` with nothing undefined, a second
    `DraftProblem`, or a `DrafterError` from either attempt) is left to
    propagate to the caller."""
    try:
        return _draft_scene(drafter, ctx, outline, scene, previous, how)
    except DraftProblem as problem:
        if not problem.undefined:
            raise
        return _draft_scene(drafter, ctx, outline, scene, previous, how, undefined=problem.undefined)


def _resolve_scene(
    root: Path,
    ctx: DraftContext,
    drafter: Drafter,
    outline: Outline,
    scene: SceneDraft,
    previous: ShotDraft | None,
    how: str,
    redraft: bool,
) -> SceneResult:
    """Reused from its saved file when current and `redraft` is not set; else freshly
    drafted, with exactly one repair call for undefined characters/locations.
    A non-`unavailable` `DrafterError` fails only this scene; `unavailable`
    propagates so the run stops immediately."""
    if not redraft:
        cached_shots = _saved_scene_shots_if_current(root, ctx, outline, scene)
        if cached_shots is not None:
            return SceneResult(scene=scene, shots=cached_shots, status="reused")

    try:
        shots = _draft_with_one_repair(drafter, ctx, outline, scene, previous, how)
    except DraftProblem as problem:
        return SceneResult(scene=scene, shots=[], status="failed", reason=problem.message)
    except DrafterError as err:
        if err.unavailable:
            raise
        return SceneResult(scene=scene, shots=[], status="failed", reason=err.message)

    _save_scene(root, scene.id, ctx.scene_hash(scene), ctx.pace, shots)
    return SceneResult(scene=scene, shots=shots, status="drafted")


def _previous_shot_for(
    root: Path, ctx: DraftContext, outline: Outline, index: int, run_results: dict[str, SceneResult]
) -> ShotDraft | None:
    """Last checked shot of the scene before `outline.scenes[index]`: from this
    run if processed, else its saved file if current, else None (always None
    for the first scene)."""
    if index == 0:
        return None
    previous_scene = outline.scenes[index - 1]
    if previous_scene.id in run_results:
        shots = run_results[previous_scene.id].shots
        return shots[-1] if shots else None
    shots = _saved_scene_shots_if_current(root, ctx, outline, previous_scene)
    return shots[-1] if shots else None


# --- orchestration ---
def run_breakdown(
    root: Path,
    film: Film,
    drafter: Drafter,
    mode: str | None = None,
    pace: str | None = None,
    only_scene: str | None = None,
    force: bool = False,
    accept_outline: bool = False,
    log: Callable[[str], None] = print,
) -> BreakdownResult:
    root = Path(root)
    script = read_script(root)
    # Refuse a run that could never be written -- an existing shot list for a whole-film
    # run, a malformed or duplicate-id shots.yaml for either -- before spending a single
    # drafter call. `assemble` re-checks this, and then checks it again under the lock.
    check_can_write(root, only_scene)
    resolved_mode = resolve_mode(mode if mode is not None else film.breakdown.mode, script)
    pace_value = pace if pace is not None else film.breakdown.pace
    style, characters, locations = read_bible(root)
    ctx = DraftContext(
        script=script,
        characters=characters,
        locations=locations,
        has_style=style is not None,
        pace=pace_value,
        min_shot_s=film.breakdown.min_shot_s,
        max_shot_s=film.breakdown.max_shot_s,
    )
    how = "agent" if resolved_mode == "agent" else "call"

    warnings: list[str] = []
    scenes: list[SceneResult] = []
    outline: Outline | None = None

    def finish(assembled: AssembleResult | None = None, stopped: str | None = None) -> BreakdownResult:
        return BreakdownResult(
            mode=resolved_mode,
            pace=pace_value,
            outline=outline,
            scenes=scenes,
            assembled=assembled,
            warnings=warnings + list(drafter.warnings),
            stopped=stopped,
        )

    try:
        if resolved_mode in ("single", "agent") and only_scene is None:
            outline, shots_by_scene, outline_warnings = _resolve_whole(root, ctx, drafter, how)
            warnings.extend(outline_warnings)
            for scene in outline.scenes:
                shots = shots_by_scene[scene.id]
                scenes.append(SceneResult(scene=scene, shots=shots, status="drafted"))
                log(f"scene {scene.id}: drafted ({len(shots)} shot(s))")
        else:
            outline, outline_warnings = _resolve_outline(
                root, ctx, drafter, force, only_scene, accept_outline
            )
            warnings.extend(outline_warnings)

            known_ids = [s.id for s in outline.scenes]
            if only_scene is not None and only_scene not in known_ids:
                listing = ", ".join(f"{s.id} ({s.heading})" for s in outline.scenes)
                raise ProjectError(f"unknown scene {only_scene!r}; known scenes: {listing}")

            targets = {only_scene} if only_scene is not None else set(known_ids)
            # A redo is asked for because that scene should change: its saved draft is
            # never reused, with or without --force.
            redraft = force or only_scene is not None
            run_results: dict[str, SceneResult] = {}
            for index, scene in enumerate(outline.scenes):
                if scene.id not in targets:
                    continue
                previous = _previous_shot_for(root, ctx, outline, index, run_results)
                scene_result = _resolve_scene(root, ctx, drafter, outline, scene, previous, how, redraft)
                run_results[scene.id] = scene_result
                scenes.append(scene_result)
                suffix = f" -- {scene_result.reason}" if scene_result.reason else ""
                log(f"scene {scene.id}: {scene_result.status}{suffix}")
    except DrafterError as err:
        if err.unavailable:
            log(f"drafter unavailable: {err.message}")
            return finish(stopped=err.message)
        warnings.append(err.message)
        return finish()
    except DraftProblem as problem:
        warnings.append(problem.message)
        return finish()

    if any(s.status == "failed" for s in scenes):
        return finish()

    shots_by_scene = {s.scene.id: s.shots for s in scenes}
    assembled = assemble(root, outline, shots_by_scene, only_scene=only_scene)
    log(f"assembled {len(assembled.written)} shot(s)")
    return finish(assembled=assembled)
