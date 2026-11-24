"""The film's sound takes: make candidates per cue through the shared take machinery, pick the best passing take
automatically, and let the user approve another or reroll. Library only — raises and returns; the CLI prints."""
from __future__ import annotations

from pathlib import Path

from ..audio import sound_takes as core
from ..audio.backend import VoiceBackend, VoiceError
from ..audio.sfx import SoundBackend
from ..audio.sound_takes import SoundOutcome, SoundTake
from ..media import MediaError
from ..project import Project, ProjectError
from ..timeline import build_film_timeline
from .plan import (AmbienceCue, Cue, ambience_window, kind_of, load_picks, load_plan, plan_problems,
                   problems_message, set_pick)


def cue_dir(project: Project, cue_id: str) -> Path:
    return project.root / "sound" / cue_id


def takes_of(project: Project, cue_id: str) -> list[SoundTake]:
    try:
        return core.read_takes(cue_dir(project, cue_id))
    except ValueError as e:
        raise ProjectError(str(e)) from e


def _seconds(cue: Cue) -> float | None:
    return None if isinstance(cue, AmbienceCue) else cue.seconds


def _lufs(project: Project, cue: Cue) -> float:
    cfg = project.film.sound
    return cfg.ambience_lufs if isinstance(cue, AmbienceCue) else cfg.effect_lufs


def cue_hash(project: Project, cue: Cue) -> str:
    return core.sound_hash(kind_of(cue), cue.prompt, project.film.sound.model, _seconds(cue))


def cue_candidates(project: Project, cue: Cue) -> list[SoundTake]:
    return core.candidates(takes_of(project, cue.id), cue_hash(project, cue))


def cue_state(project: Project, cue: Cue) -> str:
    return core.pick_state(takes_of(project, cue.id), load_picks(project).get(cue.id), cue_hash(project, cue))


def cue_audio(project: Project, cue: Cue) -> Path | None:
    if cue_state(project, cue) not in ("fresh", "needs_you"):
        return None
    pick = load_picks(project)[cue.id]
    take = next(t for t in takes_of(project, cue.id) if t.take_id == pick)
    try:
        return core.ready_audio(cue_dir(project, cue.id), take, kind_of(cue), _lufs(project, cue))
    except MediaError as e:
        raise ProjectError(str(e)) from e


def sound_problems(project: Project, backend: SoundBackend, voice: VoiceBackend) -> list[str]:
    out = list(backend.check())
    try:
        voice.check(project.film.audio.engine)
    except VoiceError as e:
        if e.fatal:
            out.append(e.message)
    return out


def _auto_pick(project: Project, cue: Cue) -> str:
    """Pick the best passing take when the cue has no usable pick. Returns a note ('picked x001') or ''."""
    if cue_state(project, cue) not in ("none", "stale"):
        return ""
    best = core.rank(cue_candidates(project, cue))
    if best is None or best[0].verdict != "pass":
        return ""
    set_pick(project, cue.id, best[0].take_id)
    return f"picked {best[0].take_id}"


def _outcome_state(project: Project, cue: Cue) -> str:
    """The cue's state, except that a cue with no usable pick whose candidates are all made (and none was
    auto-picked: all failed or unchecked) is left for the user."""
    state = cue_state(project, cue)
    if state in ("none", "stale") and len(cue_candidates(project, cue)) >= project.film.sound.candidates:
        return "needs_you"
    return state


def run_sound(project: Project, backend: SoundBackend, voice: VoiceBackend, *, cue_ids: list[str] | None = None,
              force_new: bool = False, attempts_max: int | None = None) -> list[SoundOutcome]:
    cfg = project.film.sound
    plan = load_plan(project)
    if plan is None:
        raise ProjectError("no sound.yaml — run acs film sound plan")
    problems = plan_problems(plan, project)
    if problems:
        raise ProjectError(problems_message(problems))
    cues = {c.id: c for c in plan.cues()}
    for cid in cue_ids or []:
        if cid not in cues:
            raise ProjectError(f"no sound cue '{cid}'")
    timeline = build_film_timeline(project)
    outcomes: list[SoundOutcome] = []
    for cid in cue_ids or list(cues):
        cue = cues[cid]
        window = ambience_window(timeline, cue) if isinstance(cue, AmbienceCue) else None
        made = attempts = 0
        errors: list[str] = []
        if cue_state(project, cue) in ("none", "stale") or force_new:
            while attempts < (attempts_max or cfg.candidates) and (
                    force_new or len(cue_candidates(project, cue)) < cfg.candidates):
                take = core.make_take(cue_dir(project, cid), backend, voice, cue_id=cid, kind=kind_of(cue),
                                      prompt=cue.prompt, seconds=_seconds(cue),
                                      span_s=(window[1] - window[0]) if window else None, model=cfg.model,
                                      lufs=_lufs(project, cue), cfg=cfg)
                attempts += 1
                if take.outcome == "ok":
                    made += 1
                else:
                    errors.append(take.error or "failed")
        notes = [n for n in (_auto_pick(project, cue), f"{len(errors)} failed: {errors[-1]}" if errors else "") if n]
        outcomes.append(SoundOutcome(cid, made, [t.take_id for t in cue_candidates(project, cue)],
                                     _outcome_state(project, cue), "; ".join(notes)))
    return outcomes


def approve_sound(project: Project, cue_id: str, take_id: str, *, force: bool = False) -> None:
    take = next((t for t in takes_of(project, cue_id) if t.take_id == take_id), None)
    if take is None:
        raise ProjectError(f"sound cue '{cue_id}' has no take '{take_id}'")
    if take.outcome != "ok" or not take.ready:
        raise ProjectError(f"take '{take_id}' failed to generate; it cannot be picked")
    if take.verdict == "fail" and not force:
        raise ValueError(f"take '{take_id}' failed its checks: {'; '.join(take.reasons)}")
    set_pick(project, cue_id, take_id)
