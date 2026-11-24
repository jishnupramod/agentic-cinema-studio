"""One line of sound status for `acs film status`, and the next step to take."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from ..project import Project, ProjectError
from .plan import load_plan, mistimed, needs_watching, plan_problems
from .takes import _outcome_state


@dataclass
class SoundSummary:
    state: Literal["off", "absent", "broken", "ok"]
    ready: int = 0
    needs_takes: int = 0
    needs_you: int = 0
    unwatched: list[str] = field(default_factory=list)
    mistimed: list[str] = field(default_factory=list)
    next: str = ""


def sound_summary(project: Project) -> SoundSummary:
    if not project.film.sound.enabled:
        return SoundSummary("off")
    try:
        unwatched = [s.id for s in needs_watching(project)]
        plan = load_plan(project)
    except ProjectError:
        return SoundSummary("broken", next="fix sound.yaml")
    if plan is None:
        return SoundSummary("absent", unwatched=unwatched, next="acs film sound plan")
    if plan_problems(plan, project):
        return SoundSummary("broken", next="fix sound.yaml")
    s = SoundSummary("ok", unwatched=unwatched, mistimed=sorted(mistimed(plan, project)))
    for cue in plan.cues():
        try:
            state = _outcome_state(project, cue)
        except ProjectError:
            state = "none"
        if state == "fresh":
            s.ready += 1
        elif state == "needs_you":
            s.needs_you += 1
        else:
            s.needs_takes += 1
    s.next = ("acs film sound plan" if unwatched else "acs film sound make" if s.needs_takes else "acs film preview")
    return s


def _n(count: int, one: str, many: str) -> str:
    return f"{count} {one if count == 1 else many}"


def summary_line(s: SoundSummary) -> str:
    if s.state == "off":
        return "sound: off"
    if s.state == "broken":
        return "sound: sound.yaml has problems — fix sound.yaml"
    if s.state == "absent":
        return "sound: no sound plan yet"
    parts = [_n(s.ready, "cue ready", "cues ready")]
    if s.needs_takes:
        parts.append(_n(s.needs_takes, "needs takes", "need takes"))
    if s.needs_you:
        parts.append(f"{s.needs_you} needs you")
    if s.unwatched:
        parts.append(_n(len(s.unwatched), "shot not yet watched", "shots not yet watched"))
    if s.mistimed:
        parts.append(f"{_n(len(s.mistimed), 'effect mistimed', 'effects mistimed')} ({', '.join(s.mistimed)})")
    return "sound: " + ", ".join(parts)
