"""Cast views: reference sheets and voice auditions for a film's characters and locations and a story's cast.
Read-only — every folder is checked before it is listed, so nothing here creates anything in a project."""
from __future__ import annotations

from pathlib import Path
from typing import Literal

from filmkit import sheets as fsheets
from filmkit.audio.engines import engine_licence
from filmkit.audio import voices as fvoices
from filmkit.audio.voices import AuditionRecord, VoiceSpec
from filmkit.project import Project, ProjectError
from pydantic import BaseModel, ConfigDict
from storykit import cast as scast
from storykit.models import CastEntry, SheetTake
from storykit.project import StoryProject

from ..media import media_url
from ..projects import NotFound, ProjectRef
from .edit_fields import EditField, character_fields, location_fields, story_cast_fields


class _View(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SheetView(_View):
    id: str
    file: str | None
    missing: bool
    outcome: str
    error: str | None
    approved: bool
    created: str | None


class AuditionView(_View):
    id: str
    file: str | None
    missing: bool
    text: str
    instruct: str
    verdict: str | None
    reasons: list[str]
    wer: float | None
    duration: float | None
    approved: bool


class VoiceView(_View):
    description: str
    instruct: str
    source: str
    approved: str | None
    auditions: list[AuditionView]
    licence: dict | None = None


class CastRow(_View):
    id: str
    token: str
    kind: Literal["character", "location", "place", "voice"]
    name: str
    needs_sheet: bool
    needs_voice: bool
    sheet_state: Literal["approved", "recommended", "needs_you", "none"]
    voice_state: Literal["approved", "auditioned", "none", "n/a"]
    voice_licence: Literal["noncommercial", "unknown"] | None = None   # the list banner; detail has the text


class CastDetail(_View):
    id: str
    token: str
    kind: Literal["character", "location", "place", "voice"]
    name: str
    description: str
    sheets: list[SheetView]
    pick: dict | None
    refs: list[str]
    voice: VoiceView | None
    edit: list[EditField] = []


def _file(folder: Path, name: str | None) -> Path | None:
    f = folder / name if name else None
    return f if f is not None and f.is_file() else None


def _urls(ref: ProjectRef, paths) -> list[str]:
    return [u for p in paths if (u := media_url(ref, p))]


def _voice_state(auditions: list[AuditionRecord], ready: bool) -> str:
    return "approved" if ready else "auditioned" if auditions else "none"


def _voice_licence(spec: VoiceSpec, auditions: list[AuditionRecord], project_engine: str) -> dict | None:
    """The licence of the engine behind the approved audition (else the engine this voice resolves to), or None
    when it is commercial or the engine string can't be read."""
    approved = next((a.engine for a in auditions if a.audition_id == spec.approved), None) if spec.approved else None
    try:
        lic = engine_licence(approved or spec.engine or project_engine)
    except ValueError:
        return None
    return None if lic.kind == "commercial" else {"kind": lic.kind, "text": lic.text}


def _voice_view(ref: ProjectRef, vdir: Path, spec: VoiceSpec | None, auditions: list[AuditionRecord],
                project_engine: str = "") -> VoiceView | None:
    if spec is None and not auditions:
        return None
    spec = spec or VoiceSpec()
    folder = vdir / "auditions"
    views = []
    for a in auditions:
        url = media_url(ref, f) if (f := _file(folder, a.file)) else None
        views.append(AuditionView(
            id=a.audition_id, file=url, missing=url is None, text=a.text,
            instruct=a.instruct, verdict=a.verdict, reasons=list(a.reasons), wer=a.wer, duration=a.duration,
            approved=spec.approved == a.audition_id))
    return VoiceView(description=spec.description, instruct=spec.instruct, source=spec.source,
                     approved=spec.approved, auditions=views,
                     licence=_voice_licence(spec, auditions, project_engine))


# --- film ------------------------------------------------------------------

def _film_subject(project: Project, token: str) -> fsheets.Subject:
    try:
        return fsheets.resolve(project, token)
    except ProjectError as e:
        raise NotFound(str(e)) from None


def _film_ready(project: Project, cid: str) -> bool:
    try:
        return fvoices.voice_ready(project.root, cid) is None
    except ProjectError:
        return False


def _film_name_desc(project: Project, subject: fsheets.Subject) -> tuple[str, str]:
    if subject.kind == "character":
        c = project.characters[subject.id]
        return c.name, c.description or c.tokens
    loc = project.locations[subject.id]
    return loc.name, loc.tokens


def film_cast(ref: ProjectRef, project: Project) -> list[CastRow]:
    speakers = set(fvoices.lines_by_speaker(project))
    rows = []
    for s in fsheets.all_subjects(project):
        pick, approval = fsheets.read_pick(project, s), fsheets.read_approval(project, s)
        if approval:
            sheet_state = "approved"
        elif pick and pick.status in ("recommended", "needs_you"):
            sheet_state = pick.status
        else:
            sheet_state = "none"
        voice_state = "n/a"
        if s.kind == "character":
            voice_state = _voice_state(fvoices.list_auditions(project.root, s.id), _film_ready(project, s.id))
        rows.append(CastRow(
            id=s.id, token=fsheets.cli_arg(project, s), kind=s.kind, name=_film_name_desc(project, s)[0],
            needs_sheet=any(fsheets.uses(sh, s) for sh in project.shots), needs_voice=s.id in speakers
            and s.kind == "character", sheet_state=sheet_state, voice_state=voice_state))
    return rows


def film_cast_detail(ref: ProjectRef, project: Project, token: str) -> CastDetail:
    s = _film_subject(project, token)
    name, description = _film_name_desc(project, s)
    approval, pick = fsheets.read_approval(project, s), fsheets.read_pick(project, s)
    folder = fsheets.sheets_dir(project, s)
    sheets = []
    for r in fsheets.list_records(project, s):
        url = media_url(ref, f) if (f := _file(folder, r.file)) else None
        sheets.append(SheetView(
            id=r.take_id, file=url, missing=r.outcome == "ok" and url is None,
            outcome=r.outcome, error=r.error, approved=bool(approval and approval.take_id == r.take_id),
            created=r.created))
    voice = None
    if s.kind == "character":
        voice = _voice_view(ref, fvoices.voice_dir(project.root, s.id), fvoices.load_voice(project.root, s.id),
                            fvoices.list_auditions(project.root, s.id), project.film.audio.engine)
    return CastDetail(
        id=s.id, token=fsheets.cli_arg(project, s), kind=s.kind, name=name, description=description, sheets=sheets,
        pick=pick.model_dump(include={"status", "take_id", "reason", "description_rewrite"}) if pick else None,
        refs=_urls(ref, fsheets.subject_refs(project, s)), voice=voice,
        edit=(character_fields if s.kind == "character" else location_fields)(project, s.id))


# --- story -----------------------------------------------------------------

def _entry(project: StoryProject, cid: str) -> CastEntry:
    entry = project.cast().get(cid)
    if entry is None:
        raise NotFound(f"no cast entry '{cid}'")
    return entry


def _story_ready(project: StoryProject, cid: str) -> bool:
    try:
        return scast.voice_ready(project, cid) is None
    except ProjectError:
        return False


def _sheet_takes(project: StoryProject, cid: str) -> list[SheetTake]:
    return project.records(project.cast_dir(cid) / "sheets", SheetTake)


def story_cast(ref: ProjectRef, project: StoryProject) -> list[CastRow]:
    cast = project.cast()
    board = project.storyboard()
    need_sheets, need_voices = scast.needed_cast(board, cast) if board else ([], [])
    rows = []
    for cid, e in cast.items():
        if e.kind == "voice":
            sheet_state = "none"
        elif e.sheet:
            sheet_state = "approved"
        else:
            sheet_state = "needs_you" if _sheet_takes(project, cid) else "none"
        voice_state, voice_licence = "n/a", None
        if e.kind != "place":
            vdir = project.voice_dir(cid)
            auditions = fvoices.list_auditions_at(vdir)
            voice_state = _voice_state(auditions, _story_ready(project, cid))
            try:
                spec = fvoices.load_voice_at(vdir) or VoiceSpec()
            except ProjectError:   # a malformed voice.yaml must not take the whole list down
                spec = VoiceSpec()
            lic = _voice_licence(spec, auditions, project.story.voice.engine)
            voice_licence = lic["kind"] if lic else None
        rows.append(CastRow(id=cid, token=cid, kind=e.kind, name=e.name, needs_sheet=cid in need_sheets,
                            needs_voice=cid in need_voices, sheet_state=sheet_state, voice_state=voice_state,
                            voice_licence=voice_licence))
    return rows


def story_cast_detail(ref: ProjectRef, project: StoryProject, cid: str) -> CastDetail:
    e = _entry(project, cid)
    folder = project.cast_dir(cid) / "sheets"
    sheets = []
    for t in _sheet_takes(project, cid):
        url = media_url(ref, f) if (f := _file(folder, t.file)) else None
        sheets.append(SheetView(id=t.take_id, file=url, missing=url is None,
                                outcome="ok", error=None, approved=e.sheet == t.take_id, created=t.created))
    voice = None
    if e.kind != "place":
        vdir = project.voice_dir(cid)
        voice = _voice_view(ref, vdir, fvoices.load_voice_at(vdir), fvoices.list_auditions_at(vdir), project.story.voice.engine)
    return CastDetail(id=cid, token=cid, kind=e.kind, name=e.name, description=e.description, sheets=sheets,
                      pick=None, refs=_urls(ref, scast.user_refs(project, cid)), voice=voice,
                      edit=story_cast_fields(project, cid))
