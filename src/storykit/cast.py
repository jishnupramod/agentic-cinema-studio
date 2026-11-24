"""Cast: reference sheets for characters and places, voices for speakers. Library only -- raises
and returns; the CLI prints."""

from __future__ import annotations

import os
import random
import shutil
from datetime import datetime, timezone
from pathlib import Path

from filmkit.audio.backend import VoiceBackend
from filmkit.audio.engines import parse_engine
from filmkit.audio.voices import (AuditionRecord, VoiceHints, VoiceSpec, audition_at, load_voice_at, revoice_at,
                                  write_voice_if_absent_at)
from filmkit.backends import Backend, ImageJob
from filmkit.models import Character
from filmkit.project import ProjectError

from .models import CastEntry, SheetTake, Story, Storyboard
from .project import StoryError, StoryProject, now

STORY_HINTS = VoiceHints(draft="run acs story cast or write voice.yaml", approve="acs story approve voice")

_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp"}
_NEUTRAL_LINE = "This is how I sound when I tell the story."


def speaker_lines(board: Storyboard) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for beat in board.beats:
        for line in beat.lines:
            out.setdefault(line.speaker, []).append(line.text)
    return out


def needed_cast(board: Storyboard, cast: dict[str, CastEntry]) -> tuple[list[str], list[str]]:
    sheets: list[str] = []
    for beat in board.beats:
        if beat.kind != "image":
            continue
        for cid in beat.cast:
            entry = cast.get(cid)
            if entry is not None and entry.kind != "voice" and cid not in sheets:
                sheets.append(cid)
    speakers = list(speaker_lines(board))
    voices = [c for c in speakers if c in cast and cast[c].kind != "place"]
    if "narrator" in voices:
        voices.remove("narrator")
        voices.insert(0, "narrator")
    return sheets, voices


def sheet_ready(project: StoryProject, cid: str) -> str | None:
    entry = project.cast().get(cid)
    if entry is not None and entry.sheet and project.sheet_path(cid).is_file():
        return None
    return f"no approved sheet — run acs story cast {cid}"


def voice_ready(project: StoryProject, cid: str) -> str | None:
    spec = load_voice_at(project.voice_dir(cid))
    if spec is None:
        return f"no voice — run acs story cast {cid}"
    if spec.source == "clone":
        if not spec.ref_text:
            return f"clone needs ref_text — run acs story cast {cid}"
        return None
    if not spec.approved:
        return f"voice not approved — run acs story approve voice {cid} <audition>"
    return None


def blank_descriptions(cast: dict[str, CastEntry]) -> list[str]:
    """Characters and places whose description is empty (their sheets and voices would be generic)."""
    return [cid for cid, e in cast.items() if e.kind != "voice" and not e.description.strip()]


def unknown_cast_ids(board: Storyboard, cast: dict[str, CastEntry]) -> list[str]:
    """'<beat>: unknown cast id '<id>'' for every image-beat cast id with no cast entry."""
    return [f"{beat.id}: unknown cast id '{cid}'" for beat in board.beats if beat.kind == "image"
            for cid in beat.cast if cid not in cast]


def cast_problems(project: StoryProject, board: Storyboard, *, sheets: bool, voices: bool) -> list[str]:
    cast = project.cast()
    need_sheets, need_voices = needed_cast(board, cast)
    out: list[str] = []
    if sheets:
        out += [f"{c}: {m}" for c in need_sheets if (m := sheet_ready(project, c))]
        out += unknown_cast_ids(board, cast)
    if voices:
        try:
            out += [f"{c}: {m}" for c in need_voices if (m := voice_ready(project, c))]
        except ProjectError as e:
            raise StoryError(str(e)) from e
    return out


def sheet_prompt(story: Story, entry: CastEntry, has_refs: bool) -> str:
    if entry.kind == "place":
        return f"{story.style}. Establishing view of {entry.name}: {entry.description}. No people, no text."
    text = (f"{story.style}. Character reference sheet of {entry.name}: {entry.description}. Full-body front "
            f"view and three-quarter view side by side, plus a head-and-shoulders close-up, on a plain "
            f"light-grey background, even lighting, no text, no labels.")
    return text + " Match the person in the reference images." if has_refs else text


def user_refs(project: StoryProject, cid: str) -> list[Path]:
    d = project.cast_dir(cid) / "refs"
    if not d.is_dir():
        return []
    return sorted(f for f in d.iterdir() if f.is_file() and f.suffix.lower() in _IMAGE_SUFFIXES)[:3]


def _entry(project: StoryProject, cid: str) -> CastEntry:
    entry = project.cast().get(cid)
    if entry is None:
        raise StoryError(f"no cast entry '{cid}'")
    return entry


def make_sheets(project: StoryProject, backend: Backend, cid: str, *, count: int,
                seed: int | None = None) -> list[SheetTake]:
    entry = _entry(project, cid)
    if entry.kind == "voice":
        raise StoryError(f"'{cid}' is a voice; it has no sheet")
    story = project.story
    size = story.draw_size() if entry.kind == "place" else story.sheet_size()
    refs = user_refs(project, cid)
    prompt = sheet_prompt(story, entry, bool(refs))
    out_dir = project.cast_dir(cid) / "sheets"
    takes: list[SheetTake] = []
    for i in range(count):
        take_id = project.next_id(out_dir, "s")
        take_seed = seed + i if seed is not None else random.getrandbits(32)
        job = ImageJob(prompt=prompt, negative=story.negative, seed=take_seed, width=size[0], height=size[1],
                       refs=list(refs), template=story.images.template, out_dir=out_dir, stem=take_id)
        paths = backend.generate_image(job)
        if not paths:
            raise StoryError(f"the image backend returned no file for {cid} {take_id}")
        take = SheetTake(take_id=take_id, cast_id=cid, file=Path(paths[0]).name, prompt=prompt,
                         seed=take_seed, template=story.images.template, width=size[0], height=size[1],
                         refs=[str(r.relative_to(project.root)) for r in refs], created=now())
        project.write_record(out_dir, take, take_id)
        takes.append(take)
    return takes


def approve_sheet(project: StoryProject, cid: str, take_id: str) -> None:
    _entry(project, cid)
    out_dir = project.cast_dir(cid) / "sheets"
    take = next((t for t in project.records(out_dir, SheetTake) if t.take_id == take_id), None)
    if take is None:
        raise StoryError(f"'{cid}' has no sheet take '{take_id}'")
    src = out_dir / take.file
    if not src.is_file():
        raise StoryError(f"sheet file missing: {src}")
    dest = project.sheet_path(cid)
    tmp = dest.with_name(dest.name + ".tmp")
    shutil.copyfile(src, tmp)
    try:
        os.replace(tmp, dest)
    except OSError:
        tmp.unlink(missing_ok=True)
        raise
    project.set_cast_sheet(cid, take_id)


def draft_voice_specs(project: StoryProject, drafter, ids: list[str]) -> list[str]:
    story, cast = project.story, project.cast()
    characters: dict[str, Character] = {}
    for cid in ids:
        if cid == "narrator":
            characters[cid] = Character(
                name="Narrator", tokens="narrator",
                description=f'The narrator of "{story.title}" ({story.style}); a clear, warm, engaging storyteller.')
        else:
            e = _entry(project, cid)
            characters[cid] = Character(name=e.name, description=e.description, tokens=e.name)
    board = project.storyboard()
    lines = {c: v for c, v in (speaker_lines(board) if board else {}).items() if c in characters}
    drafts = drafter.draft(characters, lines)
    written: list[str] = []
    for cid, description in drafts.items():
        if cid in characters and write_voice_if_absent_at(project.voice_dir(cid), VoiceSpec(description=description)):
            written.append(cid)
    return written


def _audio(story: Story):
    return story.voice.model_copy(update={"language": story.voice_language()})


def audition_voice(project: StoryProject, backend: VoiceBackend, cid: str, *, count: int) -> list[AuditionRecord]:
    _entry(project, cid)
    board = project.storyboard()
    first = (speaker_lines(board).get(cid) or [None])[0] if board else None
    line = _NEUTRAL_LINE
    if first:
        line = " ".join(first.split()[:25]) or _NEUTRAL_LINE
    records, _unmatched = audition_at(project.voice_dir(cid), cid, backend, _audio(project.story),
                                      count=count, line=line, hints=STORY_HINTS)
    return records


def revoice_story(project: StoryProject, engine: str = "qwen3") -> list[str]:
    """Switch the story's narration to `engine` and set every designed voice aside to be designed again
    (recorded voices stay). Returns the cast ids whose voice was set aside. Line takes go stale on their
    own: their hash includes the engine and the reference."""
    from .edit import edit_voice_engine   # edit -> report -> cast, so import it here
    parse_engine(engine)  # ValueError for an empty engine, before anything is touched
    cast_root = project.root / "cast"
    cids = sorted(d.name for d in cast_root.iterdir()) if cast_root.is_dir() else []
    for cid in cids:   # every voice.yaml must read before anything moves or the engine changes
        load_voice_at(project.voice_dir(cid))
    edit_voice_engine(project, engine.strip())
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return [cid for cid in cids if revoice_at(project.voice_dir(cid), stamp)]
