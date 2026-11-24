"""Sound and music views: the cue list of a film's or story's sound plan or a story's music plan, and one cue's
takes. Read-only — pass a project from `load_film_readonly` and nothing here creates a folder or file."""
from __future__ import annotations

from pathlib import Path
from typing import Literal

from filmkit.project import Project, ProjectError
from pydantic import BaseModel, ConfigDict
from storykit.project import StoryError, StoryProject

from ..media import media_url
from ..projects import NotFound, ProjectRef
from .edit_fields import EditField, film_cue_fields, music_cue_fields, story_cue_fields


class _View(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CueRow(_View):
    id: str
    kind: Literal["ambience", "effect", "music"]
    where: str
    prompt: str
    state: str
    picked: str | None
    note: str | None
    running: bool = False


class CueTakeView(_View):
    id: str
    file: str | None
    missing: bool
    outcome: str
    error: str | None
    verdict: str | None
    reasons: list[str]
    seconds: float | None
    picked: bool


class CueList(_View):
    cues: list[CueRow]
    notes: list[str]
    problems: list[str]


class CueDetail(_View):
    row: CueRow
    takes: list[CueTakeView]
    edit: list[EditField] = []


def _range(first: str, last: str) -> str:
    return first if first == last else f"{first}–{last}"


def _take_view(ref: ProjectRef, folder: Path, t, name: str | None, pick: str | None) -> CueTakeView:
    f = folder / name if name else None
    url = media_url(ref, f) if f is not None and f.is_file() else None
    return CueTakeView(id=t.take_id, file=url, missing=t.outcome == "ok" and url is None, outcome=t.outcome,
                       error=t.error, verdict=t.verdict, reasons=list(t.reasons), seconds=t.prepared_s,
                       picked=t.take_id == pick)


def _cue(cues: list[CueRow], cue_id: str) -> CueRow:
    row = next((c for c in cues if c.id == cue_id), None)
    if row is None:
        raise NotFound(f"no cue '{cue_id}'")
    return row


# --- film sound ------------------------------------------------------------------------------------------------

def _film_plan(project: Project):
    """(plan, problems): a broken plan is reported as a problem, an absent one has no cues."""
    from filmkit.sound.plan import load_plan, plan_problems
    try:
        plan = load_plan(project)
    except ProjectError as e:
        return None, [str(e)]
    return plan, ([] if plan is None else plan_problems(plan, project))


def _film_rows(project: Project, plan) -> list[CueRow]:
    from filmkit.sound.plan import AmbienceCue, kind_of, load_picks, mistimed, mistimed_message
    from filmkit.sound.takes import _outcome_state
    picks, late = load_picks(project), mistimed(plan, project)
    rows = []
    for cue in plan.cues():
        try:
            state = _outcome_state(project, cue)
        except ProjectError:
            state = "none"
        note = None
        if cue.id in late:
            old, new = late[cue.id]
            note = mistimed_message(cue.id, cue.shot, old, new)
        where = _range(cue.first, cue.last) if isinstance(cue, AmbienceCue) else cue.shot
        rows.append(CueRow(id=cue.id, kind=kind_of(cue), where=where, prompt=cue.prompt, state=state,
                           picked=picks.get(cue.id), note=note))
    return rows


def film_sound(ref: ProjectRef, project: Project) -> CueList:
    from filmkit.sound.plan import needs_watching
    plan, problems = _film_plan(project)
    if plan is None:
        return CueList(cues=[], notes=[], problems=problems)
    unwatched = needs_watching(project)
    notes = [f"{len(unwatched)} shots not yet watched — run acs film sound plan"] if unwatched else []
    return CueList(cues=_film_rows(project, plan), notes=notes, problems=problems)


def film_sound_cue(ref: ProjectRef, project: Project, cue_id: str) -> CueDetail:
    from filmkit.sound.plan import load_picks
    from filmkit.sound.takes import cue_dir, takes_of
    plan, _ = _film_plan(project)
    row = _cue(_film_rows(project, plan) if plan else [], cue_id)
    folder, pick = cue_dir(project, cue_id), load_picks(project).get(cue_id)
    try:
        takes = takes_of(project, cue_id)
    except ProjectError:
        takes = []
    cue = next(c for c in plan.cues() if c.id == cue_id)
    return CueDetail(row=row, takes=[_take_view(ref, folder, t, t.ready, pick) for t in takes],
                     edit=film_cue_fields(project, cue))


# --- story sound -----------------------------------------------------------------------------------------------

def _story_plan(project: StoryProject):
    from storykit.sound.plan import load_plan, plan_problems
    try:
        plan = load_plan(project)
        if plan is None:
            return None, []
        board = project.storyboard()
    except StoryError as e:
        return None, [str(e)]
    if board is None:
        return plan, ["no storyboard — run acs story board"]
    return plan, plan_problems(plan, board)


def _story_rows(project: StoryProject, plan) -> list[CueRow]:
    from storykit.sound.plan import AmbienceCue, kind_of, load_picks
    from storykit.sound.takes import cue_state
    picks = load_picks(project)
    rows = []
    for cue in plan.cues():
        try:
            state = cue_state(project, cue)
        except StoryError:
            state = "none"
        where = _range(cue.first, cue.last) if isinstance(cue, AmbienceCue) else cue.beat
        rows.append(CueRow(id=cue.id, kind=kind_of(cue), where=where, prompt=cue.prompt, state=state,
                           picked=picks.get(cue.id), note=None))
    return rows


def story_sound(ref: ProjectRef, project: StoryProject) -> CueList:
    plan, problems = _story_plan(project)
    return CueList(cues=_story_rows(project, plan) if plan else [], notes=[], problems=problems)


def story_sound_cue(ref: ProjectRef, project: StoryProject, cue_id: str) -> CueDetail:
    from storykit.sound.plan import load_picks
    from storykit.sound.takes import cue_dir, takes_of
    plan, _ = _story_plan(project)
    row = _cue(_story_rows(project, plan) if plan else [], cue_id)
    folder, pick = cue_dir(project, cue_id), load_picks(project).get(cue_id)
    try:
        takes = takes_of(project, cue_id)
    except StoryError:
        takes = []
    cue = next(c for c in plan.cues() if c.id == cue_id)
    return CueDetail(row=row, takes=[_take_view(ref, folder, t, t.ready, pick) for t in takes],
                     edit=story_cue_fields(project, cue))


# --- story music -----------------------------------------------------------------------------------------------

def _music_plan(project: StoryProject):
    """(plan, spans, problems)."""
    from storykit.music.plan import cue_spans, load_plan, plan_problems
    from storykit.timeline import build_timeline
    try:
        plan = load_plan(project)
        if plan is None:
            return None, [], []
        if project.storyboard() is None:
            return plan, [], ["no storyboard — run acs story board"]
        spans = cue_spans(build_timeline(project, allow_missing=True))
    except StoryError as e:
        return None, [], [str(e)]
    return plan, spans, plan_problems(plan, spans)


def _music_rows(project: StoryProject, plan, spans) -> list[CueRow]:
    from storykit.music.plan import load_picks
    from storykit.music.takes import cue_state
    picks, by_id = load_picks(project), {s.id: s for s in spans}
    rows = []
    for cue in plan.cues:
        span = by_id.get(cue.id)
        state, note = "none", "no chapter in the story for this cue"
        where = cue.chapter or "no chapter"
        if span is not None:
            note = None
            where = f"{span.chapter or 'whole story'} ({span.start:.0f}–{span.end:.0f} s)"
            try:
                state = cue_state(project, cue, span, project.story.music.template)
            except StoryError:
                pass
        rows.append(CueRow(id=cue.id, kind="music", where=where, prompt=f"{cue.tags}, {cue.bpm} bpm, {cue.key}",
                           state=state, picked=picks.get(cue.id), note=note))
    return rows


def story_music(ref: ProjectRef, project: StoryProject) -> CueList:
    plan, spans, problems = _music_plan(project)
    rows = _music_rows(project, plan, spans) if plan else []
    return CueList(cues=rows, notes=[], problems=problems)


def story_music_cue(ref: ProjectRef, project: StoryProject, cue_id: str) -> CueDetail:
    from storykit.music.plan import load_picks
    from storykit.music.takes import _takes, cue_dir
    plan, spans, _ = _music_plan(project)
    row = _cue(_music_rows(project, plan, spans) if plan else [], cue_id)
    folder, pick = cue_dir(project, cue_id), load_picks(project).get(cue_id)
    try:
        takes = _takes(project, cue_id)
    except StoryError:
        takes = []
    cue = next(c for c in plan.cues if c.id == cue_id)
    return CueDetail(row=row, takes=[_take_view(ref, folder, t, t.bed, pick) for t in takes],
                     edit=music_cue_fields(project, cue))
