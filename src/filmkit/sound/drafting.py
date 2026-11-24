"""`acs film sound plan`: draft the ambience once, then watch shots with a new approved video one scene at a time and
append their effects. Appends only; the user's entries are never changed."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from ..brain import BrainError
from ..brain.frames import frame_label, sample_frames
from ..brain.sound_plan import AmbienceDraft, EffectDraft, FilmSoundPlanner, ShotBrief
from ..media import MediaError
from ..models import Shot
from ..project import Project, ProjectError, file_lock
from ..timeline import FilmTimeline, build_film_timeline
from .plan import (AmbienceCue, EffectCue, SoundPlan, load_plan, needs_watching, plan_path, plan_problems,
                   problems_message, set_watched, write_plan, write_plan_locked)

ACTION_WORDS = 30


@dataclass
class PlanResult:
    created: bool
    ambience: list[str] = field(default_factory=list)
    effects: list[str] = field(default_factory=list)
    watched: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    failed: list[tuple[str, str]] = field(default_factory=list)   # (scene, error)


def _location(project: Project, shot: Shot) -> str:
    loc = project.locations.get(shot.location or "")
    return f"{loc.name} — {loc.tokens}" if loc else "-"


def shot_briefs(project: Project, timeline: FilmTimeline, shots: list[Shot], *, frames: bool) -> list[ShotBrief]:
    """Briefs in the order given. With frames, each shot's approved clip is sampled into its take's frames dir
    (brain.frames_per_clip at brain.image_px — the review's own frames when they are already there)."""
    cfg = project.film.brain
    out = []
    for shot in shots:
        span = timeline.span(shot.id)
        pics: list = []
        if frames and span is not None and span.video is not None:
            paths = sample_frames(span.video, project.frames_dir(shot.id, shot.approved.video),
                                  cfg.frames_per_clip, cfg.image_px)
            pics = [(frame_label(p), p) for p in paths]
        out.append(ShotBrief(
            id=shot.id, scene=shot.scene, length_s=span.length if span else shot.duration,
            action=" ".join(shot.action.split()[:ACTION_WORDS]), camera=shot.camera,
            characters=[project.characters[c].name for c in shot.characters if c in project.characters],
            location=_location(project, shot), dialogue=shot.dialogue, frames=pics))
    return out


def tidy_ambience(drafts: list[AmbienceDraft], project: Project) -> tuple[list[AmbienceCue], list[str]]:
    index = {s.id: n for n, s in enumerate(project.shots)}
    kept: list[tuple[int, int, AmbienceDraft]] = []
    notes: list[str] = []
    for d in sorted(drafts, key=lambda d: index.get(d.first, 10 ** 9)):
        why = None
        if d.first not in index or d.last not in index:
            why = f"unknown shot {d.first if d.first not in index else d.last}"
        elif index[d.first] > index[d.last]:
            why = f"{d.first} comes after {d.last}"
        elif not d.prompt.strip():
            why = "empty prompt"
        elif any(index[d.first] <= b and a <= index[d.last] for a, b, _ in kept):
            why = "overlaps an earlier ambience"
        if why:
            notes.append(f"dropped ambience {d.first}–{d.last}: {why}")
            continue
        kept.append((index[d.first], index[d.last], d))
    cues = [AmbienceCue(id=f"a{n:02d}", first=d.first, last=d.last, prompt=d.prompt.strip())
            for n, (_, _, d) in enumerate(kept, 1)]
    return cues, notes


def tidy_effects(drafts: list[EffectDraft], briefs: list[ShotBrief], project: Project,
                 first_n: int) -> tuple[list[EffectCue], list[str]]:
    by_id = {b.id: b for b in briefs}
    used: set[str] = set()
    cues: list[EffectCue] = []
    notes: list[str] = []
    n = first_n
    for d in drafts:
        if d.shot not in by_id:
            notes.append(f"dropped an effect for {d.shot}: not one of this call's shots")
            continue
        if d.shot in used:
            notes.append(f"dropped a second effect for {d.shot}")
            continue
        if not d.prompt.strip():
            notes.append(f"dropped an effect for {d.shot}: empty prompt")
            continue
        used.add(d.shot)
        length = by_id[d.shot].length_s
        cues.append(EffectCue(id=f"e{n:02d}", shot=d.shot, video=project.shot(d.shot).approved.video,
                              at=min(max(0.0, d.at), max(0.0, length - 0.1)),
                              seconds=min(10.0, max(1.0, d.seconds)), prompt=d.prompt.strip()))
        n += 1
    return cues, notes


def _next_effect_n(plan: SoundPlan) -> int:
    nums = [int(m.group(1)) for c in plan.effects if (m := re.match(r"^e(\d+)$", c.id))]
    return max(nums, default=0) + 1


def plan_sound(project: Project, planner: FilmSoundPlanner) -> PlanResult:
    plan = load_plan(project)
    if plan is not None:
        problems = plan_problems(plan, project)
        if problems:
            raise ProjectError(problems_message(problems))
    timeline = build_film_timeline(project)
    title, style = project.film.title, project.style.preamble
    result = PlanResult(created=plan is None)
    if plan is None:
        drafts = planner.ambience(title, style, shot_briefs(project, timeline, project.shots, frames=False))
        ambience, notes = tidy_ambience(drafts, project)
        plan = SoundPlan(ambience=ambience)
        write_plan(project, plan)
        result.ambience = [c.id for c in ambience]
        result.notes += notes
        if not ambience:
            result.notes.append("no ambience drafted — delete sound.yaml to try again")
    pending = ([s for s in project.shots if s.approved.video] if result.created else needs_watching(project))
    scenes: dict[str, list[Shot]] = {}
    for shot in pending:
        scenes.setdefault(shot.scene, []).append(shot)
    for scene, shots in scenes.items():
        try:
            briefs = shot_briefs(project, timeline, shots, frames=True)
            drafts = planner.effects(title, style, scene, briefs)
        except (BrainError, MediaError) as e:
            result.failed.append((scene, str(e)))
            continue
        # The brain took a while: re-read the plan under its lock and append to it, so a cue edited meanwhile
        # (a studio edit) is kept and the new ids follow the plan on disk.
        with file_lock(plan_path(project)):
            plan = load_plan(project) or SoundPlan()
            effects, notes = tidy_effects(drafts, briefs, project, _next_effect_n(plan))
            plan = SoundPlan(ambience=plan.ambience, effects=[*plan.effects, *effects])
            write_plan_locked(project, plan)
        set_watched(project, {s.id: s.approved.video for s in shots})
        result.effects += [c.id for c in effects]
        result.watched += [s.id for s in shots]
        result.notes += notes
    return result
