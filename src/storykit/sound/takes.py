"""Sound takes: generate with the sound backend, prepare (trim, level), check (words, gaps), rank, pick, and
staleness. Library only -- raises and returns; the CLI prints. The per-take machinery lives in
filmkit.audio.sound_takes; this module binds it to a story's cues, folders and picks."""

from __future__ import annotations

from pathlib import Path

from filmkit.audio import sound_takes as core
from filmkit.audio.backend import VoiceBackend, VoiceError
from filmkit.audio.sfx import SoundBackend
from filmkit.audio.sound_takes import (AMBIENCE_MARGIN_S, LOOP_CROSS_S, MAX_AMBIENCE_S, MIN_SOUND_S,  # noqa: F401
                                       SoundOutcome, SoundTake)
from filmkit.media import MediaError

from ..project import StoryError, StoryProject
from ..timeline import build_timeline
from .plan import (AmbienceCue, Cue, ambience_window, kind_of, load_picks, load_plan, plan_problems, problems_message, set_pick)


def cue_dir(project: StoryProject, cue_id: str) -> Path:
    return project.root / "sound" / cue_id


def _seconds(cue: Cue) -> float | None:
    return None if isinstance(cue, AmbienceCue) else cue.seconds


def _span(window: tuple[float, float] | None) -> float | None:
    return (window[1] - window[0]) if window else None


def sound_hash(cue: Cue, model: str) -> str:
    return core.sound_hash(kind_of(cue), cue.prompt, model, _seconds(cue))


def requested_seconds(cue: Cue, window: tuple[float, float] | None) -> float:
    return core.requested_seconds(kind_of(cue), _seconds(cue), _span(window))


def _level_for(project: StoryProject, cue: Cue) -> float:
    cfg = project.story.sound
    return cfg.ambience_lufs if isinstance(cue, AmbienceCue) else cfg.effect_lufs


def _level_file(cue: Cue, src: Path, dst: Path, lufs: float) -> None:
    core.level_file(kind_of(cue), src, dst, lufs)


def generate_take(project: StoryProject, backend: SoundBackend, voice: VoiceBackend, cue: Cue,
                  window: tuple[float, float] | None) -> SoundTake:
    cfg = project.story.sound
    return core.make_take(cue_dir(project, cue.id), backend, voice, cue_id=cue.id, kind=kind_of(cue),
                          prompt=cue.prompt, seconds=_seconds(cue), span_s=_span(window), model=cfg.model,
                          lufs=_level_for(project, cue), cfg=cfg)


def _takes(project: StoryProject, cue_id: str) -> list[SoundTake]:
    return project.records(cue_dir(project, cue_id), SoundTake)


def takes_of(project: StoryProject, cue_id: str) -> list[SoundTake]:
    """Every take of a cue, failed ones included, oldest first."""
    return _takes(project, cue_id)


def candidates(project: StoryProject, cue: Cue) -> list[SoundTake]:
    return core.candidates(_takes(project, cue.id), sound_hash(cue, project.story.sound.model))


rank = core.rank


def _picked(project: StoryProject, cue: Cue) -> SoundTake | None:
    pick = load_picks(project).get(cue.id)
    return next((t for t in _takes(project, cue.id) if t.take_id == pick), None) if pick else None


def cue_state(project: StoryProject, cue: Cue) -> str:
    return core.pick_state(_takes(project, cue.id), load_picks(project).get(cue.id),
                           sound_hash(cue, project.story.sound.model))


def cue_audio(project: StoryProject, cue: Cue) -> Path | None:
    """The picked take's prepared sound at the current level; None when there is no fresh pick."""
    if cue_state(project, cue) not in ("fresh", "needs_you"):
        return None
    take = _picked(project, cue)
    try:
        return core.ready_audio(cue_dir(project, cue.id), take, kind_of(cue), _level_for(project, cue))
    except MediaError as e:
        raise StoryError(str(e)) from e


def sound_problems(project: StoryProject, backend: SoundBackend, voice: VoiceBackend) -> list[str]:
    out = list(backend.check())
    try:
        voice.check(project.story.voice.engine)
    except VoiceError as e:
        if e.fatal:
            out.append(e.message)
    return out


def run_sound(project: StoryProject, backend: SoundBackend, voice: VoiceBackend, *,
              cue_ids: list[str] | None = None, force_new: bool = False,
              attempts_max: int | None = None) -> list[SoundOutcome]:
    cfg = project.story.sound
    plan = load_plan(project)
    if plan is None:
        raise StoryError("no sound.yaml — run acs story sound, which drafts it")
    problems = plan_problems(plan, project.storyboard())
    if problems:
        raise StoryError(problems_message(problems))
    cues = {c.id: c for c in plan.cues()}
    for cid in cue_ids or []:
        if cid not in cues:
            raise StoryError(f"no sound cue '{cid}'")
    timeline = build_timeline(project, allow_missing=True)
    outcomes: list[SoundOutcome] = []
    for cid in cue_ids or list(cues):
        cue = cues[cid]
        window = ambience_window(timeline, cue) if isinstance(cue, AmbienceCue) else None
        state = cue_state(project, cue)
        if state not in ("none", "stale") and not force_new:
            outcomes.append(SoundOutcome(cid, 0, [t.take_id for t in candidates(project, cue)], state))
            continue
        made = attempts = 0
        errors: list[str] = []
        while attempts < (attempts_max or cfg.candidates) and (force_new or len(candidates(project, cue)) < cfg.candidates):
            take = generate_take(project, backend, voice, cue, window)
            attempts += 1
            if take.outcome == "ok":
                made += 1
            else:
                errors.append(take.error or "failed")
        note = f"{len(errors)} failed: {errors[-1]}" if errors else ""
        outcomes.append(SoundOutcome(cid, made, [t.take_id for t in candidates(project, cue)],
                                     cue_state(project, cue), note))
    return outcomes


def approve_sound(project: StoryProject, cue_id: str, take_id: str, *, force: bool = False) -> None:
    take = next((t for t in _takes(project, cue_id) if t.take_id == take_id), None)
    if take is None:
        raise StoryError(f"sound cue '{cue_id}' has no take '{take_id}'")
    if take.outcome != "ok" or not take.ready:
        raise StoryError(f"take '{take_id}' failed to generate; it cannot be picked")
    if take.verdict == "fail" and not force:
        raise ValueError(f"take '{take_id}' failed its checks: {'; '.join(take.reasons)}")
    set_pick(project, cue_id, take_id)
