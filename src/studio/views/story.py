"""Story views: the beat list, one beat's takes, and the renders. Read-only — storykit's read paths
(`storyboard`, `records`) never create folders, and nothing here writes."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict
from storykit.models import Beat, ImageTake, LineTake
from storykit.project import StoryProject
from storykit.report import _image_state, _line_state

from ..media import media_url
from ..projects import NotFound, ProjectRef
from .edit_fields import EditField, beat_fields


class _View(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ImageTakeView(_View):
    id: str
    file: str | None
    missing: bool
    outcome: str
    error: str | None
    verdict: str
    problems: list[str]
    picked: bool
    created: str | None


class LineTakeView(_View):
    id: str
    file: str | None
    missing: bool
    outcome: str
    verdict: str
    wer: float | None
    transcript: str | None
    reasons: list[str]
    duration: float | None
    picked: bool


class LineView(_View):
    n: int
    speaker: str
    text: str
    stale: bool
    takes: list[LineTakeView]
    picked: str | None


class BeatRow(_View):
    id: str
    kind: str
    summary: str
    image_picked: bool
    lines_voiced: int
    lines_total: int
    flags: list[str]
    thumb: str | None
    line: str | None
    note: str | None
    needs_you: bool
    waiting: Literal["image", "line"] | None


class StoryView(_View):
    name: str
    title: str
    aspect: str
    beats: list[BeatRow]
    status_line: str


class BeatDetail(_View):
    id: str
    kind: str
    picture: str
    cast: list[str]
    card: dict | None
    overlay: str | None
    image_takes: list[ImageTakeView]
    lines: list[LineView]
    image_stale: bool
    edit: list[EditField]


class RenderView(_View):
    preview: dict | None
    final: dict | None


def _exists(folder: Path, name: str | None) -> Path | None:
    f = folder / name if name else None
    return f if f is not None and f.is_file() else None


def _image_takes(project: StoryProject, beat_id: str) -> list[ImageTake]:
    return project.records(project.beat_images_dir(beat_id), ImageTake)


def _line_takes(project: StoryProject, beat_id: str, n: int) -> list[LineTake]:
    return project.records(project.line_dir(beat_id, n), LineTake)


def _image_view(ref: ProjectRef, project: StoryProject, beat: Beat, t: ImageTake) -> ImageTakeView:
    f = _exists(project.beat_images_dir(beat.id), t.file)
    url = media_url(ref, f) if f else None
    return ImageTakeView(
        id=t.take_id, file=url, missing=t.outcome == "ok" and url is None,
        outcome=t.outcome, error=t.error, verdict=t.verdict, problems=[p.what for p in t.problems],
        picked=beat.image == t.take_id, created=t.created)


def _line_view(ref: ProjectRef, project: StoryProject, beat: Beat, n: int, t: LineTake) -> LineTakeView:
    f = _exists(project.line_dir(beat.id, n), t.file)
    url = media_url(ref, f) if f else None
    return LineTakeView(
        id=t.take_id, file=url, missing=t.outcome == "ok" and url is None,
        outcome=t.outcome, verdict=t.verdict, wer=t.wer, transcript=t.transcript, reasons=list(t.reasons),
        duration=t.duration, picked=beat.lines[n - 1].take == t.take_id)


def _summary(beat: Beat) -> str:
    if beat.kind == "card" and beat.card is not None:
        return (beat.card.title or beat.card.heading)[:80]
    return beat.picture[:80]


def _beat_stale(project: StoryProject, beat: Beat) -> bool:
    return (beat.kind == "image" and _image_state(project, beat) == "stale") or any(
        _line_state(project, beat, n) == "stale" for n in range(1, len(beat.lines) + 1))


APPROVED = "approved ✓"
_ABBREVIATIONS = {"e.g", "i.e", "etc", "vs", "mr", "mrs", "ms", "dr", "st", "no", "approx"}


def first_sentence(text: str) -> str:
    """The first sentence of a review problem, for a pencilled note. A full stop after a common abbreviation
    ("e.g.", "Dr.") does not end it."""
    text = text.strip()
    for m in re.finditer(r"[.!?](?=\s+)", text):
        if m.group() == ".":
            word = re.search(r"([\w.]+)$", text[:m.start()])
            if word and word.group(1).lower() in _ABBREVIATIONS:
                continue
        return text[:m.end()]
    return text


def _ok_takes(takes: list) -> list:
    return [t for t in takes if t.outcome == "ok"]


def _waiting(project: StoryProject, beat: Beat, takes: list[ImageTake]) -> tuple[str | None, list[LineTake]]:
    """What waits on you, as the board shows it: "image" when the beat has image takes but none picked, else "line"
    when a line has takes but none picked (with that line's takes), else None. A fresh pick that failed its check
    is not waiting: storykit's Images and Voice stages count it done ("flagged by the check")."""
    if beat.kind == "image" and not beat.image and _ok_takes(takes):
        return "image", []
    for n, line in enumerate(beat.lines, 1):
        if not line.take:
            line_takes = _ok_takes(_line_takes(project, beat.id, n))
            if line_takes:
                return "line", line_takes
    return None, []


def _note(project: StoryProject, beat: Beat, takes: list[ImageTake], waiting: str | None,
          line_takes: list[LineTake]) -> str | None:
    """Claude's pencilled note, from existing review problems only (never a new check).
    Waiting on you: the first problem of the newest take of what waits. Otherwise a picked picture reads
    "approved ✓", unless its fresh pick was flagged by the check: then its first problem."""
    if waiting == "image":
        newest = _ok_takes(takes)[-1]
        return first_sentence(newest.problems[0].what) if newest.problems else None
    if waiting == "line":
        newest = line_takes[-1]
        return first_sentence(newest.reasons[0]) if newest.reasons else None
    picked = next((t for t in takes if t.take_id == beat.image), None) if beat.image else None
    if picked is None:
        return None
    if picked.problems and _image_state(project, beat) == "needs_you":
        return first_sentence(picked.problems[0].what)
    return APPROVED


def _flags(project: StoryProject, beat: Beat, running: set[str], waiting: str | None) -> list[str]:
    flags = ["needs_you"] if waiting else []
    if _beat_stale(project, beat):
        flags.append("stale")
    if beat.id in running:
        flags.append("running")
    return flags


def _thumb(ref: ProjectRef, project: StoryProject, beat: Beat, takes: list[ImageTake],
           waiting: str | None) -> str | None:
    """The picked picture, or the newest take while a picture waits on you."""
    if beat.image:
        take = next((t for t in takes if t.take_id == beat.image), None)
    else:
        take = _ok_takes(takes)[-1] if waiting == "image" else None
    f = _exists(project.beat_images_dir(beat.id), take.file if take else None)
    return media_url(ref, f) if f else None


def _row(ref: ProjectRef, project: StoryProject, beat: Beat, running: set[str]) -> BeatRow:
    takes = _image_takes(project, beat.id) if beat.kind == "image" else []
    waiting, line_takes = _waiting(project, beat, takes)
    flags = _flags(project, beat, running, waiting)
    return BeatRow(id=beat.id, kind=beat.kind, summary=_summary(beat), image_picked=bool(beat.image),
                   lines_voiced=sum(1 for ln in beat.lines if ln.take), lines_total=len(beat.lines),
                   flags=flags, thumb=_thumb(ref, project, beat, takes, waiting),
                   line=beat.lines[0].text if beat.lines else None,
                   note=_note(project, beat, takes, waiting, line_takes),
                   needs_you=waiting is not None, waiting=waiting)


def story_view(ref: ProjectRef, project: StoryProject, running: set[str]) -> StoryView:
    board = project.storyboard()
    story = project.story
    if board is None:
        return StoryView(name=ref.name, title=story.title, aspect=story.aspect, beats=[],
                         status_line="no storyboard yet")
    rows = [_row(ref, project, b, running) for b in board.beats]
    image_beats = [b for b in board.beats if b.kind == "image"]
    lines = [ln for b in board.beats for ln in b.lines]
    status = (f"{sum(1 for b in image_beats if b.image)}/{len(image_beats)} beats with a picture · "
              f"{sum(1 for ln in lines if ln.take)}/{len(lines)} lines voiced")
    return StoryView(name=ref.name, title=story.title, aspect=story.aspect, beats=rows, status_line=status)


def beat_detail(ref: ProjectRef, project: StoryProject, beat_id: str) -> BeatDetail:
    board = project.storyboard()
    beat = next((b for b in board.beats if b.id == beat_id), None) if board else None
    if beat is None:
        raise NotFound(f"no beat '{beat_id}'")
    return BeatDetail(
        id=beat.id, kind=beat.kind, picture=beat.picture, cast=list(beat.cast),
        card=beat.card.model_dump() if beat.card else None, overlay=beat.overlay,
        image_takes=[_image_view(ref, project, beat, t) for t in _image_takes(project, beat.id)],
        image_stale=beat.kind == "image" and _image_state(project, beat) == "stale", edit=beat_fields(project, beat),
        lines=[LineView(n=n, speaker=ln.speaker, text=ln.text, picked=ln.take,
                        stale=_line_state(project, beat, n) == "stale",
                        takes=[_line_view(ref, project, beat, n, t) for t in _line_takes(project, beat.id, n)])
               for n, ln in enumerate(beat.lines, 1)])


def _render(ref: ProjectRef, project: StoryProject, name: str) -> dict | None:
    f = project.export_dir / name
    if not f.is_file():
        return None
    url = media_url(ref, f)
    return {"file": url, "rendered": f.stat().st_mtime, "path": f"{project.export_dir.name}/{name}"} if url else None


def render_view(ref: ProjectRef, project: StoryProject) -> RenderView:
    return RenderView(preview=_render(ref, project, "preview.mp4"), final=_render(ref, project, "story.mp4"))
