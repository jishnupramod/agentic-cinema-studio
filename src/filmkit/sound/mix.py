"""Where the film's sound goes: the ambience and effect clips laid out on the shot timeline, ready to place (preview)
or write out (export). Missing, stale and mistimed cues are left out and reported, never fatal."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from ..audio.mix import EFFECT_FADE_IN_S, EFFECT_FADE_OUT_S, Placed, ambience_placements
from ..audio.prep import duration_of
from ..media import MediaError
from ..project import Project, ProjectError
from ..timeline import FilmTimeline
from .plan import (SoundPlan, ambience_window, effect_time, load_plan, mistimed, mistimed_message, plan_problems)
from .takes import cue_audio

SOUND_ABSENT = "no sound.yaml — run acs film sound plan"
SOUND_BROKEN = "sound.yaml has problems — sound left off"


@dataclass
class SoundLayout:
    ambience: list[Placed] = field(default_factory=list)
    effects: list[Placed] = field(default_factory=list)
    left_out: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def load_for_mix(project: Project) -> tuple[SoundPlan | None, str | None]:
    try:
        plan = load_plan(project)
    except ProjectError as e:
        return None, f"{SOUND_BROKEN}: {e}"
    if plan is None:
        return None, SOUND_ABSENT
    problems = plan_problems(plan, project)
    if problems:
        return None, f"{SOUND_BROKEN}: " + "; ".join(problems)
    return plan, None


def _audio(project: Project, plan: SoundPlan, cue_id: str) -> Path | None:
    try:
        return cue_audio(project, plan.cue(cue_id))
    except ProjectError:
        return None


def layout_sound(project: Project, timeline: FilmTimeline, plan: SoundPlan, work: Path) -> SoundLayout:
    lay = SoundLayout()
    spans = []
    for cue in plan.ambience:
        w = ambience_window(timeline, cue)
        if w is None:
            lay.left_out.append(cue.id)
        else:
            spans.append((cue.id, *w))
    lay.ambience, missing = ambience_placements(spans, lambda cid: _audio(project, plan, cid), work)
    lay.left_out += missing
    off = mistimed(plan, project)
    for cue in plan.effects:
        if cue.id in off:
            lay.left_out.append(cue.id)
            lay.notes.append(mistimed_message(cue.id, cue.shot, *off[cue.id]))
            continue
        at, audio = effect_time(timeline, cue), _audio(project, plan, cue.id)
        if at is None or audio is None:
            lay.left_out.append(cue.id)
            continue
        try:
            length = duration_of(audio)
        except MediaError:
            lay.left_out.append(cue.id)
            continue
        lay.effects.append(Placed(audio, at, length, EFFECT_FADE_IN_S, EFFECT_FADE_OUT_S, cue=cue.id))
    return lay
