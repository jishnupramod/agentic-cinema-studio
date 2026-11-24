"""Sound under the voice: the ambience and effects tracks, laid out from the plan on the timeline."""

from __future__ import annotations

from pathlib import Path

from filmkit.audio.mix import (AMBIENCE_FADE_S, EFFECT_FADE_IN_S, EFFECT_FADE_OUT_S, Placed,  # noqa: F401
                               ambience_placements, place)
from filmkit.media import MediaError

from ..music.prep import duration_of
from ..project import StoryError, StoryProject
from ..timeline import Timeline
from .plan import SoundPlan, ambience_window, effect_time, load_plan, plan_problems
from .takes import cue_audio


def ambience_clips(project: StoryProject, timeline: Timeline, plan: SoundPlan,
                   work: Path) -> tuple[list[Placed], list[str]]:
    """One clip per ambience cue over its window; touching cues overlap by the fade and crossfade (qsin)."""
    spans: list[tuple[str, float, float]] = []
    missing: list[str] = []
    for cue in plan.ambience:
        w = ambience_window(timeline, cue)
        if w is None:
            missing.append(cue.id)
        else:
            spans.append((cue.id, *w))
    placed, more = ambience_placements(spans, lambda cid: cue_audio(project, plan.cue(cid)), work)
    return placed, missing + more


def effect_clips(project: StoryProject, timeline: Timeline, plan: SoundPlan) -> tuple[list[Placed], list[str]]:
    out: list[Placed] = []
    missing: list[str] = []
    for cue in plan.effects:
        at, audio = effect_time(timeline, cue), cue_audio(project, cue)
        if at is None or audio is None:
            missing.append(cue.id)
            continue
        try:
            length = duration_of(audio)
        except MediaError:
            missing.append(cue.id)
            continue
        out.append(Placed(audio, at, length, EFFECT_FADE_IN_S, EFFECT_FADE_OUT_S, cue=cue.id))
    return out, missing


def build_sound_tracks(project: StoryProject, timeline: Timeline, ambience_dst: Path, effects_dst: Path,
                       work: Path) -> tuple[list[str], str | None]:
    """Write both tracks. Returns (missing cue ids, note). The note is set, and no tracks are written, when sound
    is left out entirely: no sound.yaml, or one with problems."""
    try:
        plan = load_plan(project)
    except StoryError as e:
        return [], f"sound left out — fix sound.yaml: {e}"
    if plan is None:
        return [], "no sound.yaml — run acs story sound"
    problems = plan_problems(plan, project.storyboard())
    if problems:
        return [], "sound left out — fix sound.yaml: " + "; ".join(problems)
    work.mkdir(parents=True, exist_ok=True)
    amb, m1 = ambience_clips(project, timeline, plan, work)
    eff, m2 = effect_clips(project, timeline, plan)
    place(amb, timeline.total, ambience_dst)
    place(eff, timeline.total, effects_dst)
    return m1 + m2, None
