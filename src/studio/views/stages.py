"""Stage views: the pipeline's stages for a film or story, each with the job that moves it on. Read-only."""
from __future__ import annotations

from typing import Literal

from filmkit.stages import NextStep, Stage
from filmkit.stages import next_step as film_next_step
from filmkit.stages import stages as film_stage_list
from pydantic import BaseModel, ConfigDict
from storykit.stages import next_step as story_next_step
from storykit.stages import stages as story_stage_list

from ..jobs import JOB_TABLE
from ..projects import ProjectRef


class _View(BaseModel):
    model_config = ConfigDict(extra="forbid")


COMMAND_JOBS: dict[str, tuple[str, dict]] = {      # library command -> (job kind, options)
    "acs film breakdown": ("film.breakdown", {}), "acs film sheets draw": ("film.sheets_draw", {}),
    "acs film voices draft": ("film.voices_draft", {}), "acs film voices audition": ("film.voices_audition", {}),
    "acs film dialogue": ("film.dialogue_all", {}), "acs film direct keyframes": ("film.direct_keyframes", {}),
    "acs film direct videos": ("film.direct_videos", {}), "acs film sound plan": ("film.sound_plan", {}),
    "acs film sound make": ("film.sound_make", {}), "acs film preview": ("film.preview", {}),
    "acs film export": ("film.export", {}),
    "acs story write": ("story.write", {}), "acs story board": ("story.board", {"mode": "keep"}),
    "acs story cast": ("story.cast_all", {}),
    "acs story voice": ("story.voice", {}), "acs story music": ("story.music_all", {}),
    "acs story sound": ("story.sound_all", {}), "acs story images": ("story.images", {}),
    "acs story render": ("story.render", {}), "acs story export": ("story.export", {}),
    "acs story publish": ("story.publish", {"redraft": "false"}),
}
APPROVE_JOBS = {"sheets": "film.sheets_approve_recommended", "dialogue": "film.approve_recommended",
                "keyframes": "film.approve_recommended", "videos": "film.approve_recommended"}
# whole-stage jobs: refused while the project's chain runs, and a chain does not start while one is pending
# (single-item rerolls stay allowed)
CHAIN_GUARDED_JOBS = frozenset({k for k, _ in COMMAND_JOBS.values()} | set(APPROVE_JOBS.values()) | {"story.auto"})
STAGE_JOBS: dict[str, dict[str, tuple[str, ...]]] = {   # project kind -> stage id -> the job kinds acting on it
    "film": {
        "breakdown": ("film.breakdown",),
        "sheets": ("film.sheets_draw", "film.sheets_approve_recommended"),
        "voices": ("film.voices_draft", "film.voices_audition"),
        "dialogue": ("film.dialogue_all", "film.approve_recommended"),
        "keyframes": ("film.direct_keyframes", "film.approve_recommended"),
        "videos": ("film.direct_videos", "film.approve_recommended"),
        "sound": ("film.sound_plan", "film.sound_make"),
        "preview": ("film.preview",),
        "export": ("film.export",),
    },
    "story": {
        "write": ("story.write",), "board": ("story.board",), "cast": ("story.cast_all",),
        "voice": ("story.voice",), "music": ("story.music_all",), "sound": ("story.sound_all",),
        "images": ("story.images",), "render": ("story.render",), "export": ("story.export",),
        "publish": ("story.publish", "story.thumbnail_redo", "story.thumbnail_accept"),
    },
}   # `acs film approve --recommended` approves dialogue, keyframe and video picks alike, so it acts on all three


class OptionView(_View):
    name: str
    values: list[str]
    default: str


class StageRow(_View):
    id: str
    label: str
    state: Literal["done", "ready", "needs_you", "blocked", "off"]
    skipped: bool
    detail: str
    job: str | None
    job_options: dict[str, str]
    options: list[OptionView]
    approve_job: str | None
    running: bool
    last_job: dict | None


class NextStepView(_View):
    stage: str | None
    label: str | None
    why: str
    needs_you: bool
    job: str | None
    job_options: dict[str, str]
    approve_job: str | None


class StagesView(_View):
    stages: list[StageRow]
    next: NextStepView
    chain: dict | None


def _job_for(command: str | None) -> tuple[str | None, dict[str, str]]:
    if command is None:
        return None, {}
    kind, preset = COMMAND_JOBS[command]
    return kind, dict(preset)


def _approve_for(project_kind: str, stage_id: str, needs_you: bool) -> str | None:
    return APPROVE_JOBS.get(stage_id) if project_kind == "film" and needs_you else None


def _options(job: str | None) -> list[OptionView]:
    if job is None:
        return []
    return [OptionView(name=n, values=list(v), default=v[0]) for n, v in JOB_TABLE[job].options.items()]


def _mine(jobs: list, ref: ProjectRef) -> list:
    return [j for j in jobs if j.project == {"kind": ref.kind, "name": ref.name}]


def _row(ref: ProjectRef, st: Stage, jobs: list) -> StageRow:
    job, preset = _job_for(st.command)
    approve = _approve_for(ref.kind, st.id, st.state == "needs_you")
    kinds = set(STAGE_JOBS[ref.kind].get(st.id, ()))
    mine = [j for j in jobs if j.kind in kinds]
    last = max(mine, key=lambda j: j.created, default=None)
    return StageRow(id=st.id, label=st.label, state=st.state, skipped=st.skipped, detail=st.detail, job=job,
                    job_options=preset,
                    options=_options(job), approve_job=approve,
                    running=any(j.state in ("queued", "running") for j in mine),
                    last_job=last.model_dump() if last else None)


def _view(ref: ProjectRef, stage_list: list[Stage], nxt: NextStep, jobs: list, chain) -> StagesView:
    mine = _mine(jobs, ref)
    labels = {s.id: s.label for s in stage_list}
    job, preset = _job_for(nxt.command)
    return StagesView(
        stages=[_row(ref, s, mine) for s in stage_list],
        next=NextStepView(stage=nxt.stage, label=labels.get(nxt.stage) if nxt.stage else None, why=nxt.why,
                          needs_you=nxt.needs_you, job=job, job_options=preset,
                          approve_job=_approve_for(ref.kind, nxt.stage or "", nxt.needs_you)),
        chain=chain.model_dump() if chain is not None else None)


def film_stages(ref: ProjectRef, project, jobs: list, chain=None) -> StagesView:
    """`chain` is the project's Chain (or None); it is shown as is."""
    return _view(ref, film_stage_list(project), film_next_step(project), jobs, chain)


def story_stages(ref: ProjectRef, project, jobs: list, chain=None) -> StagesView:
    return _view(ref, story_stage_list(project), story_next_step(project), jobs, chain)
