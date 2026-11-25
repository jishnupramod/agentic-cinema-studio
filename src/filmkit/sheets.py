"""Reference sheets for characters and locations: choose what needs one, draw candidates through the keyframe
template, have the brain recommend one, approve a candidate into refs/. Library only -- raises and returns; the CLI
prints."""

from __future__ import annotations

import itertools
import os
import random
import re
import shutil
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator, Literal

from PIL import Image

from .backends import Backend, BackendError, ImageJob, TemplateInfo
from .brain import BrainError
from .brain.sheet_pick import SheetPicker, SheetSubject
from .models import SheetApproval, SheetPickRecord, SheetRecord, Shot
from .pipeline import PreflightError
from .project import IMAGE_EXTS, Project, ProjectError, atomic_write_text

Kind = Literal["character", "location"]

CHARACTER_LAYOUT = ("Full-body front view and three-quarter view side by side, plus a head-and-shoulders close-up, "
                    "on a plain light-grey background, even lighting, no text, no lettering, no labels")
LOCATION_LAYOUT = "No people, no text, no lettering"
EXTRA_NEGATIVE = "checkerboard, transparency grid"

_ID_RE = re.compile(r"^s(\d{3,})")
_RECORD_RE = re.compile(r"^s\d{3,}\.json$")

# PreflightError is re-exported: callers catch it from here.


class SheetError(ProjectError):
    pass


@dataclass(frozen=True)
class Subject:
    kind: Kind
    id: str

    @property
    def label(self) -> str:
        return f"{self.kind} {self.id}"

    @property
    def token(self) -> str:
        return f"{self.kind}:{self.id}"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# --- where things live -------------------------------------------------------

def bible_dir(project: Project, subject: Subject) -> Path:
    sub = "characters" if subject.kind == "character" else "locations"
    return project.root / "bible" / sub / subject.id


def sheets_dir(project: Project, subject: Subject) -> Path:
    return bible_dir(project, subject) / "sheets"


def subject_refs(project: Project, subject: Subject) -> list[Path]:
    if subject.kind == "character":
        return project.character_refs(subject.id)
    return project.location_refs(subject.id)


# --- which subjects ----------------------------------------------------------

def all_subjects(project: Project) -> list[Subject]:
    return ([Subject("character", c) for c in sorted(project.characters)]
            + [Subject("location", loc) for loc in sorted(project.locations)])


def used_subjects(project: Project) -> list[Subject]:
    """Characters, then locations, that some shot uses and the bible defines (each group sorted by id)."""
    chars = {c for s in project.shots for c in s.characters if c in project.characters}
    locs = {s.location for s in project.shots if s.location and s.location in project.locations}
    return ([Subject("character", c) for c in sorted(chars)]
            + [Subject("location", loc) for loc in sorted(locs)])


def uses(shot: Shot, subject: Subject) -> bool:
    if subject.kind == "character":
        return subject.id in shot.characters
    return shot.location == subject.id


def resolve(project: Project, token: str) -> Subject:
    """A command-line id -> Subject. `kind:id` names the kind outright; a bare id must be unambiguous."""
    if ":" in token:
        kind, _, sid = token.partition(":")
        if kind not in ("character", "location"):
            raise SheetError(f"unknown kind '{kind}' in '{token}' — write character:ID or location:ID")
        known = project.characters if kind == "character" else project.locations
        if sid not in known:
            raise SheetError(f"unknown {kind} '{sid}'")
        return Subject(kind, sid)
    is_char, is_loc = token in project.characters, token in project.locations
    if is_char and is_loc:
        raise SheetError(f"'{token}' is both a character and a location — write character:{token} "
                         f"or location:{token}")
    if is_char:
        return Subject("character", token)
    if is_loc:
        return Subject("location", token)
    raise SheetError(f"unknown character or location '{token}'")


def cli_arg(project: Project, subject: Subject) -> str:
    """How to name `subject` on the command line: its id, or kind:id when a character and a location share it."""
    shared = subject.id in project.characters and subject.id in project.locations
    return subject.token if shared else subject.id


def plan_targets(project: Project, tokens: list[str] | None) -> tuple[list[Subject], list[tuple[Subject, str]]]:
    """(subjects to draw, subjects skipped with why). Named ids are resolved, de-duplicated, in the order given, and
    always drawn. With none: every used subject with no image in refs/, except those whose recommendation is still
    waiting for approval."""
    if tokens:
        out: list[Subject] = []
        for token in tokens:
            subject = resolve(project, token)
            if subject not in out:
                out.append(subject)
        return out, []
    drawn: list[Subject] = []
    skipped: list[tuple[Subject, str]] = []
    for subject in used_subjects(project):
        if subject_refs(project, subject):
            continue
        pick = read_pick(project, subject)
        if pick and pick.status == "recommended" and pick.take_id:
            arg = cli_arg(project, subject)
            skipped.append((subject, f"recommendation {pick.take_id} is waiting — approve it "
                                     f"(acs film sheets approve {arg} {pick.take_id}) or name the id to redraw"))
        else:
            drawn.append(subject)
    return drawn, skipped


def targets(project: Project, tokens: list[str] | None) -> list[Subject]:
    """The subjects `plan_targets` would draw."""
    return plan_targets(project, tokens)[0]


# --- prompts -----------------------------------------------------------------

def _sentences(*parts: str) -> str:
    return " ".join(f"{p.strip().rstrip('.')}." for p in parts if p and p.strip())


def _description(project: Project, subject: Subject, override: str | None) -> str:
    if override:
        return override
    if subject.kind == "character":
        return project.characters[subject.id].tokens
    return project.locations[subject.id].tokens


def _name(project: Project, subject: Subject) -> str:
    if subject.kind == "character":
        return project.characters[subject.id].name
    return project.locations[subject.id].name


def sheet_prompt(project: Project, subject: Subject, override: str | None = None) -> str:
    # The name stays out of the prompt: the model letters it into the picture, and cfg 1 ignores negatives.
    desc = _description(project, subject, override)
    if subject.kind == "character":
        return _sentences(project.style.preamble, f"Reference drawings of one character: {desc}", CHARACTER_LAYOUT)
    return _sentences(project.style.preamble, f"Wide establishing view: {desc}", LOCATION_LAYOUT)


def sheet_negative(project: Project) -> str:
    return ", ".join(p for p in (project.style.negative.strip(), EXTRA_NEGATIVE) if p)


def picker_subject(project: Project, subject: Subject, override: str | None = None) -> SheetSubject:
    return SheetSubject(id=subject.id, kind="character" if subject.kind == "character" else "place",
                        name=_name(project, subject), description=_description(project, subject, override),
                        title=project.film.title, style=project.style.preamble)


# --- records -----------------------------------------------------------------

def seed_stream(seed: int | None) -> Iterator[int]:
    if seed is not None:
        return itertools.count(seed)
    return iter(lambda: random.getrandbits(32), None)


def next_sheet_id(folder: Path) -> str:
    """After the highest sNNN on any file (image or record), so an orphaned image is never overwritten."""
    top = 0
    if folder.is_dir():
        for f in folder.iterdir():
            m = _ID_RE.match(f.name)
            if m and f.is_file():
                top = max(top, int(m.group(1)))
    return f"s{top + 1:03d}"


def write_record(project: Project, subject: Subject, rec: SheetRecord) -> None:
    atomic_write_text(sheets_dir(project, subject) / f"{rec.take_id}.json", rec.model_dump_json(indent=2))


def list_records(project: Project, subject: Subject) -> list[SheetRecord]:
    folder = sheets_dir(project, subject)
    if not folder.is_dir():
        return []
    files = sorted(f for f in folder.iterdir() if _RECORD_RE.match(f.name))
    return [SheetRecord.model_validate_json(f.read_text()) for f in files]


# --- drawing -----------------------------------------------------------------

def prepare(project: Project, backend: Backend) -> TemplateInfo:
    """Check the keyframe template only: the shot list is not validated (a missing character ref is what this
    command fixes)."""
    template = project.film.keyframe_template
    issues = backend.check([template])
    if issues:
        raise PreflightError([i.message for i in issues])
    info = backend.template_info(template)
    if info.kind != "image":
        raise PreflightError([f"keyframe_template '{template}' is kind '{info.kind}', expected 'image'"])
    return info


def draw_round(project: Project, backend: Backend, subject: Subject, *, info: TemplateInfo, count: int,
               seeds: Iterator[int], round_no: int = 1, override: str | None = None, log=print) -> list[SheetRecord]:
    """Draw `count` candidates. Never raises for a drawing failure: that candidate is recorded as failed."""
    folder = sheets_dir(project, subject)
    folder.mkdir(parents=True, exist_ok=True)
    template = project.film.keyframe_template
    width, height = project.film.keyframe_size()
    refs = project.style_refs()[:1] if info.max_refs > 0 else []
    prompt, negative = sheet_prompt(project, subject, override), sheet_negative(project)
    out: list[SheetRecord] = []
    for _ in range(count):
        take_id = next_sheet_id(folder)
        rec = SheetRecord(take_id=take_id, subject=subject.kind, subject_id=subject.id, outcome="ok",
                          prompt=prompt, negative=negative, seed=next(seeds), template=template, width=width,
                          height=height, refs=[str(r.relative_to(project.root)) for r in refs],
                          description_override=override, round=round_no, backend=backend.name, created=_now())
        log(f"{subject.label}: drawing {take_id} …")
        t0 = time.monotonic()
        try:
            files = backend.generate_image(ImageJob(prompt=prompt, negative=negative, seed=rec.seed, width=width,
                                                    height=height, refs=list(refs), template=template,
                                                    out_dir=folder, stem=take_id))
            rec.file = Path(files[0]).name
            try:
                with Image.open(folder / rec.file) as im:
                    im.verify()
            except Exception as e:
                rec.file, rec.outcome, rec.error = None, "failed", f"unreadable image: {e}"
        except BackendError as e:
            rec.outcome, rec.error = "failed", str(e)
        except Exception as e:   # an unattended run must survive any single candidate blowing up
            rec.outcome, rec.error = "failed", f"{type(e).__name__}: {e}"
        rec.elapsed_s = round(time.monotonic() - t0, 1)
        write_record(project, subject, rec)
        out.append(rec)
    return out


# --- a whole run -------------------------------------------------------------

Status = Literal["recommended", "needs_you", "unreviewed", "failed"]


@dataclass
class SheetOutcome:
    subject: Subject
    drawn: list[str] = field(default_factory=list)   # candidate ids drawn this run, both rounds, in order
    failed: int = 0
    status: Status = "failed"
    take_id: str | None = None
    reason: str = ""
    rewrite: str = ""          # the brain's literal description, offered as a suggestion for the bible


@dataclass
class DrawResult:
    outcomes: list[SheetOutcome]
    skipped: list[tuple[Subject, str]] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not any(o.status == "failed" for o in self.outcomes)


def read_pick(project: Project, subject: Subject) -> SheetPickRecord | None:
    path = sheets_dir(project, subject) / "pick.json"
    return SheetPickRecord.model_validate_json(path.read_text()) if path.is_file() else None


def write_pick(project: Project, subject: Subject, rec: SheetPickRecord) -> None:
    atomic_write_text(sheets_dir(project, subject) / "pick.json", rec.model_dump_json(indent=2))


def _judge(project: Project, picker: SheetPicker, subject: Subject, recs: list[SheetRecord], *, round_no: int,
           override: str | None) -> SheetOutcome:
    folder = sheets_dir(project, subject)
    ok = [(r.take_id, folder / r.file) for r in recs if r.outcome == "ok" and r.file]
    out = SheetOutcome(subject, drawn=[r.take_id for r in recs], failed=sum(r.outcome == "failed" for r in recs))
    if not ok:
        first_error = next((r.error for r in recs if r.error), "")
        out.status, out.reason = "failed", f"no candidate drew: {first_error}" if first_error else "no candidate drew"
    else:
        try:
            pick = picker.pick(picker_subject(project, subject, override), ok)
        except BrainError as e:
            out.status, out.reason = "unreviewed", f"brain unavailable: {e.message}"
        else:
            out.reason = pick.reason
            if pick.take_id is None:
                out.status, out.rewrite = "needs_you", pick.description_rewrite
            else:
                out.status, out.take_id = "recommended", pick.take_id
    write_pick(project, subject, SheetPickRecord(status=out.status, take_id=out.take_id, reason=out.reason,
                                                 description_rewrite=out.rewrite,
                                                 candidates=[tid for tid, _ in ok], round=round_no, created=_now()))
    return out


def _draw_subject(project: Project, backend: Backend, picker: SheetPicker, subject: Subject, *, info: TemplateInfo,
                  seeds: Iterator[int], log) -> SheetOutcome:
    count = project.film.sheets.candidates
    first = _judge(project, picker, subject,
                   draw_round(project, backend, subject, info=info, count=count, seeds=seeds, log=log),
                   round_no=1, override=None)
    if first.status != "needs_you" or not first.rewrite:
        return first
    log(f"{subject.label}: no candidate fits ({first.reason}); drawing again from a literal description")
    second = _judge(project, picker, subject,
                    draw_round(project, backend, subject, info=info, count=count, seeds=seeds, round_no=2,
                               override=first.rewrite, log=log),
                    round_no=2, override=first.rewrite)
    second.drawn = first.drawn + second.drawn
    second.failed += first.failed
    second.rewrite = second.rewrite or first.rewrite
    return second


def draw_sheets(project: Project, backend: Backend, picker: SheetPicker, tokens: list[str] | None = None, *,
                seed: int | None = None, log=print) -> DrawResult:
    """Resolve the targets (raising SheetError before anything is drawn), then draw and judge each in turn."""
    subjects, skipped = plan_targets(project, tokens)
    if not subjects:
        return DrawResult([], skipped)
    info = prepare(project, backend)
    seeds = seed_stream(seed)
    outcomes = []
    for subject in subjects:
        o = _draw_subject(project, backend, picker, subject, info=info, seeds=seeds, log=log)
        log(f"{subject.label}: {o.status}{' ' + o.take_id if o.take_id else ''} — {o.reason}")
        outcomes.append(o)
    return DrawResult(outcomes, skipped)


# --- approving ---------------------------------------------------------------

@dataclass
class Approval:
    subject: Subject
    take_id: str
    path: Path                 # the file written into refs/
    stale: list[str]           # shots with keyframes drawn before this sheet


@dataclass
class RecommendedResult:
    approved: list[Approval] = field(default_factory=list)
    skipped: list[tuple[Subject, str]] = field(default_factory=list)


def read_approval(project: Project, subject: Subject) -> SheetApproval | None:
    path = sheets_dir(project, subject) / "approved.json"
    return SheetApproval.model_validate_json(path.read_text()) if path.is_file() else None


def stale_keyframes(project: Project, subject: Subject) -> list[str]:
    """Shots using `subject` that already have a generated keyframe. Reads only: never creates take folders."""
    out = []
    for shot in project.shots:
        if not uses(shot, subject) or not (project.root / "takes" / shot.id / "keyframe").is_dir():
            continue
        if not any(t.outcome == "ok" and t.source == "generated" for t in project.list_takes(shot.id, "keyframe")):
            continue
        approved = f" (approved {shot.approved.keyframe})" if shot.approved.keyframe else ""
        out.append(f"{shot.id} has keyframes drawn before this sheet{approved} — redo them if they no longer match")
    return out


def _approve(project: Project, subject: Subject, take_id: str) -> Approval:
    arg = cli_arg(project, subject)
    rec = next((r for r in list_records(project, subject) if r.take_id == take_id), None)
    if rec is None:
        raise SheetError(f"{subject.label} has no sheet candidate '{take_id}' — run acs film sheets draw {arg}")
    if rec.outcome != "ok" or not rec.file:
        raise SheetError(f"{subject.label} candidate {take_id} failed to draw — pick another "
                         f"(acs film sheets status)")
    src = sheets_dir(project, subject) / rec.file
    if not src.is_file():
        raise SheetError(f"sheet file missing: {src}")
    refs = bible_dir(project, subject) / "refs"
    refs.mkdir(parents=True, exist_ok=True)
    dest = refs / f"00_sheet{src.suffix.lower()}"
    tmp = dest.with_name(dest.name + ".tmp")
    shutil.copyfile(src, tmp)
    try:
        os.replace(tmp, dest)
    except OSError:
        tmp.unlink(missing_ok=True)
        raise
    for old in refs.iterdir():     # an older sheet of another type or case. By identity, not name: on a
        # case-insensitive disk 00_sheet.PNG *is* the new 00_sheet.png; on a case-sensitive one it's a stale copy
        if (old.stem.lower() == "00_sheet" and old.suffix.lower() in IMAGE_EXTS
                and (old.is_symlink() or not old.samefile(dest))):
            old.unlink()
    atomic_write_text(sheets_dir(project, subject) / "approved.json",
                      SheetApproval(take_id=take_id, approved=_now()).model_dump_json(indent=2))
    return Approval(subject, take_id, dest, stale_keyframes(project, subject))


def approve_sheet(project: Project, token: str, take_id: str) -> Approval:
    return _approve(project, resolve(project, token), take_id)


def approve_recommended(project: Project, tokens: list[str] | None = None) -> RecommendedResult:
    """Approve each subject's recommended take: the named ones, or every subject with a pick.json."""
    subjects = targets(project, tokens) if tokens else [s for s in all_subjects(project) if read_pick(project, s)]
    result = RecommendedResult()
    for subject in subjects:
        pick = read_pick(project, subject)
        if pick is None:
            result.skipped.append((subject, f"no recommendation — run acs film sheets draw "
                                            f"{cli_arg(project, subject)}"))
        elif pick.take_id is None:
            result.skipped.append((subject, f"no recommended take ({pick.status}): {pick.reason}"))
        elif (a := read_approval(project, subject)) and a.take_id == pick.take_id and any(
                f.name.startswith("00_sheet.") for f in subject_refs(project, subject)):
            result.skipped.append((subject, f"{pick.take_id} is already approved"))
        elif not tokens and (a := read_approval(project, subject)) and a.take_id != pick.take_id \
                and a.approved > pick.created:
            result.skipped.append((subject, f"you approved {a.take_id} after this recommendation — to use it "
                                            f"anyway: acs film sheets approve {cli_arg(project, subject)} "
                                            f"{pick.take_id}"))
        else:
            try:
                result.approved.append(_approve(project, subject, pick.take_id))
            except SheetError as e:
                result.skipped.append((subject, str(e)))
    return result


# --- status ------------------------------------------------------------------

@dataclass
class StatusRow:
    subject: Subject
    used_by: int
    refs: int
    candidates: int           # candidates that drew
    recommended: str          # a take id, a status word (needs_you, unreviewed, failed) or "-"
    approved: str             # a take id or "-"


def status_rows(project: Project) -> list[StatusRow]:
    rows = []
    for subject in all_subjects(project):
        pick, approval = read_pick(project, subject), read_approval(project, subject)
        rows.append(StatusRow(
            subject=subject,
            used_by=sum(uses(s, subject) for s in project.shots),
            refs=len(subject_refs(project, subject)),
            candidates=sum(r.outcome == "ok" for r in list_records(project, subject)),
            recommended=(pick.take_id or pick.status) if pick else "-",
            approved=approval.take_id if approval else "-",
        ))
    return rows
