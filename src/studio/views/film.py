"""Film views: the shot list, one shot's takes, and the preview. Read-only — pass a project from
`load_film_readonly` so listing never creates folders."""
from __future__ import annotations

from pathlib import Path
from typing import Literal

from filmkit.brain import read_review
from filmkit.director import attempts_for
from filmkit.freshness import ShotFreshness, shot_freshness
from filmkit.models import Shot, Status, TakeRecord
from filmkit.project import Project, ProjectError
from pydantic import BaseModel, ConfigDict

from ..media import media_url
from ..projects import NotFound, ProjectRef
from .edit_fields import EditField, shot_fields
from .story import APPROVED, first_sentence


class _View(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ReviewView(_View):
    verdict: str
    summary: str
    problems: list[str]


class TakeView(_View):
    id: str
    file: str | None
    missing: bool
    outcome: str
    error: str | None
    review: ReviewView | None
    approved: bool
    created: str | None


class DialogueTakeView(_View):
    id: str
    file: str | None
    missing: bool
    outcome: str
    verdict: str | None
    wer: float | None
    transcript: str | None
    reasons: list[str]
    duration: float | None
    approved: bool


class ShotRow(_View):
    id: str
    scene: str
    status: str
    duration: float
    flags: list[str]
    thumb: str | None
    line: str | None
    note: str | None
    needs_you: bool
    waiting: Literal["keyframe", "video"] | None


class FilmView(_View):
    name: str
    title: str
    fps: int
    width: int
    height: int
    shots: list[ShotRow]
    status_line: str
    sound_line: str | None


class ShotDetail(_View):
    id: str
    scene: str
    duration: float
    action: str
    camera: str
    characters: list[str]
    location: str | None
    dialogue: str | None
    approved: dict[str, str | None]
    keyframes: list[TakeView]
    videos: list[TakeView]
    dialogue_takes: list[DialogueTakeView]
    sound_here: list[dict]
    stale: dict[str, str]
    edit: list[EditField]


class PreviewView(_View):
    file: str | None
    rendered: float | None


def _take_file(project: Project, shot_id: str, rec: TakeRecord) -> Path | None:
    return project.take_dir(shot_id, rec.kind) / rec.file if rec.file else None


def _review_view(project: Project, shot_id: str, take_id: str) -> ReviewView | None:
    rev = read_review(project, shot_id, take_id)
    if rev is None:
        return None
    return ReviewView(verdict=rev.verdict, summary=rev.summary, problems=[p.what for p in rev.problems])


def _take_view(ref: ProjectRef, project: Project, shot_id: str, rec: TakeRecord, approved: str | None) -> TakeView:
    f = _take_file(project, shot_id, rec)
    url = media_url(ref, f) if f is not None and f.is_file() else None
    return TakeView(
        id=rec.take_id, file=url,
        missing=rec.outcome == "ok" and url is None, outcome=rec.outcome, error=rec.error,
        review=_review_view(project, shot_id, rec.take_id), approved=rec.take_id == approved, created=rec.created)


def _stage(shot: Shot) -> tuple[str, str | None] | None:
    """The kind of take this shot is waiting on and its approved id, or None when it is done."""
    if shot.status in (Status.planned, Status.keyframe_ready):
        return "keyframe", shot.approved.keyframe
    if shot.status in (Status.keyframe_approved, Status.video_ready):
        return "video", shot.approved.video
    return None


def _stale_has_candidates(project: Project, shot: Shot, fresh: ShotFreshness) -> bool:
    """A stale shot with fresh takes to choose from waits for you, as in the stages: the keyframe's while it is
    stale, else the video's. The folder is checked first (listing takes creates it)."""
    kind = "keyframe" if fresh.keyframe.state == "stale" else "video" if fresh.video.state == "stale" else None
    if kind is None or not (project.root / "takes" / shot.id / kind).is_dir():
        return False
    return bool(attempts_for(project, shot.id, kind))


def _flags(project: Project, shot: Shot, running: set[str]) -> tuple[list[str], str | None]:
    """The row's flags, and the kind of take that waits on you (None when nothing does)."""
    flags: list[str] = []
    waiting = None
    stage = _stage(shot)
    if stage:
        kind, approved = stage
        takes = project.list_takes(shot.id, kind)
        ok = [t for t in takes if t.outcome == "ok"]
        ready = shot.status in (Status.keyframe_ready, Status.video_ready)
        if ready and ok and ok[-1].take_id != approved and (approved is None or ok[-1].take_id > approved):
            flags.append("needs_you")
            waiting = kind
        if takes and takes[-1].outcome == "failed":
            flags.append("failed")
    fresh = shot_freshness(project, shot)
    if fresh.stale():
        if "needs_you" not in flags and _stale_has_candidates(project, shot, fresh):
            flags.insert(0, "needs_you")
            waiting = "keyframe" if fresh.keyframe.state == "stale" else "video"
        flags.append("stale")
    if shot.id in running:
        flags.append("running")
    return flags, waiting


def _thumb(ref: ProjectRef, project: Project, shot: Shot) -> str | None:
    if not shot.approved.keyframe:
        return None
    try:
        f = project.take_file(shot.id, shot.approved.keyframe)
    except ProjectError:
        return None
    return media_url(ref, f) if f.is_file() else None


def _note(project: Project, shot: Shot, waiting: str | None) -> str | None:
    """Claude's pencilled note on a shot, from existing reviews only (never a new check): when a take waits on you,
    the first problem of the newest take of that kind; "approved ✓" once the shot is fully approved; else nothing
    (the panel's stage tag says what comes next)."""
    if waiting:
        if not (project.root / "takes" / shot.id / waiting).is_dir():
            return None
        ok = [t for t in project.list_takes(shot.id, waiting) if t.outcome == "ok"]
        rev = read_review(project, shot.id, ok[-1].take_id) if ok else None
        return first_sentence(rev.problems[0].what) if rev is not None and rev.problems else None
    return APPROVED if shot.status == Status.approved else None


def _row(ref: ProjectRef, project: Project, shot: Shot, running: set[str]) -> ShotRow:
    flags, waiting = _flags(project, shot, running)
    return ShotRow(id=shot.id, scene=shot.scene, status=shot.status.value, duration=shot.duration, flags=flags,
                   thumb=_thumb(ref, project, shot), line=shot.action or None, note=_note(project, shot, waiting),
                   needs_you="needs_you" in flags, waiting=waiting)


def film_view(ref: ProjectRef, project: Project, running: set[str]) -> FilmView:
    shots = project.shots
    done = sum(1 for s in shots if s.status == Status.approved)
    sound_line = None
    if project.film.sound.enabled:
        from filmkit.sound.status import sound_summary, summary_line
        sound_line = summary_line(sound_summary(project))
    return FilmView(
        name=ref.name, title=project.film.title, fps=project.film.fps, width=project.film.width,
        height=project.film.height,
        shots=[_row(ref, project, s, running) for s in shots],
        status_line=f"{done}/{len(shots)} shots approved", sound_line=sound_line)


def _dialogue_views(ref: ProjectRef, project: Project, shot: Shot) -> list[DialogueTakeView]:
    folder = project.root / "takes" / shot.id / "dialogue"
    if not folder.is_dir():          # list_dialogue_takes would create it
        return []
    from filmkit.audio.takes import list_dialogue_takes
    out = []
    for t in list_dialogue_takes(project.root, shot.id):
        url = media_url(ref, folder / t.file) if t.file and (folder / t.file).is_file() else None
        out.append(DialogueTakeView(
            id=t.take_id, file=url,
            missing=t.outcome == "ok" and url is None,
            outcome=t.outcome, verdict=t.verdict, wer=t.wer, transcript=t.transcript, reasons=list(t.reasons),
            duration=t.duration, approved=t.take_id == shot.approved.dialogue))
    return out


def _sound_here(project: Project, shot: Shot) -> list[dict]:
    if not project.film.sound.enabled:
        return []
    from filmkit.sound.plan import AmbienceCue, kind_of, load_plan
    from filmkit.sound.takes import cue_state
    try:
        plan = load_plan(project)
    except ProjectError:
        return []
    if plan is None:
        return []
    ids = [s.id for s in project.shots]
    out = []
    for cue in plan.cues():
        if isinstance(cue, AmbienceCue):
            if cue.first not in ids or cue.last not in ids or not ids.index(cue.first) <= ids.index(shot.id) <= ids.index(cue.last):
                continue
        elif cue.shot != shot.id:
            continue
        try:
            state = cue_state(project, cue)
        except ProjectError:
            state = "none"
        out.append({"id": cue.id, "kind": kind_of(cue), "prompt": cue.prompt, "state": state})
    return out


def shot_detail(ref: ProjectRef, project: Project, shot_id: str) -> ShotDetail:
    try:
        shot = project.shot(shot_id)
    except ProjectError:
        raise NotFound(f"no shot '{shot_id}'") from None
    return ShotDetail(
        id=shot.id, scene=shot.scene, duration=shot.duration, action=shot.action, camera=shot.camera,
        characters=list(shot.characters), location=shot.location, dialogue=shot.dialogue,
        approved=shot.approved.model_dump(),
        keyframes=[_take_view(ref, project, shot.id, t, shot.approved.keyframe) for t in project.list_takes(shot.id, "keyframe")],
        videos=[_take_view(ref, project, shot.id, t, shot.approved.video) for t in project.list_takes(shot.id, "video")],
        dialogue_takes=_dialogue_views(ref, project, shot), sound_here=_sound_here(project, shot),
        stale=shot_freshness(project, shot).stale(), edit=shot_fields(project, shot))


def preview_view(ref: ProjectRef, project: Project) -> PreviewView:
    f = project.root / "export" / "preview.mp4"
    if not f.is_file():
        return PreviewView(file=None, rendered=None)
    url = media_url(ref, f)
    return PreviewView(file=url, rendered=f.stat().st_mtime if url else None)
