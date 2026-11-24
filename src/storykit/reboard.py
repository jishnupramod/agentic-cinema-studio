"""`acs story board` end to end: a first storyboard, a fresh one, or — when the script changed — a re-storyboard that
keeps what the edit didn't touch: unchanged chapters are regrouped without the brain, changed ones are re-drafted
with their previous beats, takes carry over by content, music and sound are remapped, and the result is committed
through a repeatable journal (docs/superpowers/specs/2026-10-07-storykit-reboard-carryover-design.md)."""
from __future__ import annotations

import os
import shutil
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Literal

import yaml

from filmkit.project import atomic_write_text

from . import journal
from .board import (BoardDraft, DraftBeat, _collect_stubs, _draft_chunk, _takes_exist, assemble, overlay_problems,
                    run_board, speaker_stubs, validate_draft)
from .carry import Carry, plan_carry
from .chapters import (Pairing, beats_fingerprint, beats_title, board_chapters, music_cues, pair_chapters,
                       split_units, units_chapter, units_fingerprint, units_title)
from .journal import Step
from .models import Beat, CastEntry, Storyboard
from .music import plan as music_plan
from .project import StoryError, StoryProject, _board_lock, _dump
from .remap import MusicRemap, SoundRemap, remap_music, remap_sound
from .script import NARRATOR, ScriptProblem, Unit, parse_script, script_hash
from .sound import plan as sound_plan

if TYPE_CHECKING:
    from .brain.boarder import Boarder

CHANGED_WHILE = "the storyboard changed while re-storyboarding — run Storyboard again"
WATCHED = ("storyboard.yaml", "sound.yaml", "music.yaml", "music/picks.yaml", "sound/picks.yaml")


@dataclass
class BoardResult:
    board: Storyboard
    mode: Literal["new", "fresh", "keep", "unchanged", "finished"]
    chapters_reused: int = 0
    chapters_total: int = 0
    pictures_kept: int = 0
    pictures_total: int = 0
    lines_kept: int = 0
    lines_total: int = 0
    sound_dropped: list[str] = field(default_factory=list)
    music_removed: list[str] = field(default_factory=list)

    def summary(self) -> str:
        if self.mode == "unchanged":
            return "the storyboard is up to date"
        if self.mode == "finished":
            return "finished an interrupted re-storyboard"
        if self.mode != "keep":
            return f"{len(self.board.beats)} beats"
        return (f"reused {self.chapters_reused} of {self.chapters_total} chapters; kept {self.pictures_kept} of "
                f"{self.pictures_total} pictures and {self.lines_kept} of {self.lines_total} lines; "
                f"{self.pictures_total - self.pictures_kept} pictures and {self.lines_total - self.lines_kept} "
                f"lines to make")


def _snapshot(root: Path) -> dict[str, bytes | None]:
    return {name: (root / name).read_bytes() if (root / name).is_file() else None for name in WATCHED}


def finish_interrupted(project: StoryProject) -> bool:
    with _board_lock(project.root):
        stage = journal.pending(project.root)
        if stage is None:
            return False
        journal.run_journal(project.root, stage)
        return True


def _totals(board: Storyboard) -> dict[str, int]:
    return {"pictures_total": sum(1 for b in board.beats if b.kind == "image"),
            "lines_total": sum(len(b.lines) for b in board.beats)}


def board_story(project: StoryProject, boarder: "Boarder", *, pace: str | None = None,
                fresh: bool = False) -> BoardResult:
    journal.discard_unjournaled(project.root)
    finished = finish_interrupted(project)
    snap = _snapshot(project.root)
    old = project.storyboard()
    if old is None or fresh:
        board = run_board(project, boarder, pace=pace, force=old is not None or _takes_exist(project))
        return BoardResult(board, "new" if old is None else "fresh", **_totals(board))
    if not project.script_path.is_file():
        raise StoryError(f"missing file: {project.script_path}")
    text = project.script_path.read_text(encoding="utf-8")
    if script_hash(text) == old.script_hash:
        return BoardResult(old, "finished" if finished else "unchanged", **_totals(old))
    return _reboard(project, boarder, old, text, pace, snap)


# --- drafting ------------------------------------------------------------------------------

def _reuse(chunk: list[Unit], group: list[Beat], cast: dict[str, CastEntry], pace: str) -> BoardDraft | None:
    """The old chapter's beats laid over the new chapter's units, beat by beat, when that reproduces it."""
    beats: list[DraftBeat] = []
    k = 0
    for ob in group:
        part = chunk[k:k + len(ob.units)]
        k += len(ob.units)
        ids = [u.id for u in part if u.kind != "overlay"]
        if len(part) != len(ob.units) or not ids:
            return None
        beats.append(DraftBeat(units=ids, kind=ob.kind, picture=ob.picture, cast=list(ob.cast), move=ob.move))
    draft = BoardDraft(beats=beats, cast=[])
    if k != len(chunk) or validate_draft(chunk, draft, cast, pace):
        return None
    return draft


def _assemble_checked(parsed, drafts, text, groups, reused_from) -> tuple[Storyboard, list[int]]:
    """Assemble, then name the reused chapters whose regrouped beats don't reproduce the old ones."""
    board = assemble(parsed, drafts, script_hash(text))
    bad, k = [], 0
    for i, draft in enumerate(drafts):
        new_beats = board.beats[k:k + len(draft.beats)]
        k += len(draft.beats)
        group = reused_from[i]
        if group is not None and any(beats_fingerprint([n]) != beats_fingerprint([o]) or n.kind != o.kind
                                     for n, o in zip(new_beats, group)):
            bad.append(i)
    return board, bad


def _reboard(project: StoryProject, boarder: "Boarder", old: Storyboard, text: str, pace: str | None,
             snap: dict[str, bytes | None]) -> BoardResult:
    cast = project.cast()
    parsed = parse_script(text, {cid: e.name for cid, e in cast.items()})
    problems = overlay_problems(parsed)
    if problems:
        raise ScriptProblem(problems)
    for stub in speaker_stubs(parsed, cast):
        project.write_cast_if_absent(stub.id, CastEntry(kind="character", name=stub.name))
    if any(u.kind == "speech" and u.speaker == NARRATOR for u in parsed.units):
        project.write_cast_if_absent("narrator", CastEntry(kind="voice", name="Narrator"))
    cast = project.cast()
    pace = pace or project.story.pace
    story = project.story.model_copy(update={"pace": pace})

    chunks, groups = split_units(parsed.units), board_chapters(old)
    pairing = pair_chapters([units_fingerprint(c) for c in chunks], [units_title(c) for c in chunks],
                            [beats_fingerprint(g) for g in groups], [beats_title(g) for g in groups])
    pending: dict[str, CastEntry] = {}
    filled: dict[str, str] = {}
    drafts: list[BoardDraft] = []
    reused_from: list[list[Beat] | None] = []

    def draft_with_brain(i: int) -> BoardDraft:
        pair = pairing.pairs[i]
        previous = groups[pair.old] if pair.old is not None else None
        draft = _draft_chunk(boarder, chunks[i], {**pending, **cast}, story, pace, previous=previous)
        _collect_stubs(draft, cast, pending, filled)
        return draft

    for pair in pairing.pairs:
        group = groups[pair.old] if pair.how == "reused" else None
        draft = _reuse(chunks[pair.new], group, cast, pace) if group is not None else None
        drafts.append(draft if draft is not None else draft_with_brain(pair.new))
        reused_from.append(group if draft is not None else None)
    new, bad = _assemble_checked(parsed, drafts, text, groups, reused_from)
    if bad:
        for i in bad:
            drafts[i], reused_from[i] = draft_with_brain(i), None
        new, _ = _assemble_checked(parsed, drafts, text, groups, reused_from)

    reused: dict[str, str] = {}
    paired_old: dict[str, list[str]] = {}
    k = 0
    for i, draft in enumerate(drafts):
        ids = [b.id for b in new.beats[k:k + len(draft.beats)]]
        k += len(draft.beats)
        pair = pairing.pairs[i]
        if reused_from[i] is not None:
            reused.update(zip(ids, [b.id for b in reused_from[i]]))
        elif pair.old is not None:
            for nid in ids:
                paired_old[nid] = [b.id for b in groups[pair.old]]

    for cid, entry in pending.items():
        project.write_cast_if_absent(cid, entry)
    for cid, description in filled.items():
        project.fill_cast_description(cid, description)

    carry = plan_carry(project, old, new, reused, paired_old)
    sound = _remap_sound(project, old, carry)
    music = _remap_music(project, pairing, music_cues([c[0].kind == "chapter" for c in chunks]),
                         music_cues([g[0].card is not None and g[0].card.type == "chapter" for g in groups]),
                         [units_chapter(c) for c in chunks])
    _commit(project, carry, sound, music, snap)
    return BoardResult(carry.board, "keep", chapters_reused=sum(1 for g in reused_from if g is not None),
                       chapters_total=len(chunks), pictures_kept=carry.pictures_kept,
                       pictures_total=carry.pictures_total, lines_kept=carry.lines_kept, lines_total=carry.lines_total,
                       sound_dropped=sound.dropped if sound else [], music_removed=music.removed if music else [])


def _remap_sound(project: StoryProject, old: Storyboard, carry: Carry) -> SoundRemap | None:
    try:
        plan = sound_plan.load_plan(project)
        picks = sound_plan.load_picks(project)
    except StoryError:
        return None                      # a broken sound.yaml is left for the Sound stage to report
    return remap_sound(plan, picks, old, carry.board, carry.beat_map) if plan is not None else None


def _remap_music(project: StoryProject, pairing: Pairing, new_cues: list[str | None], old_cues: list[str | None],
                 chapters: list[str]) -> MusicRemap | None:
    try:
        plan = music_plan.load_plan(project)
        picks = music_plan.load_picks(project)
    except StoryError:
        return None
    return remap_music(plan, picks, pairing, new_cues, old_cues, chapters) if plan is not None else None


# --- staging and commit ----------------------------------------------------------------------

def _rewrite_sidecars(folder: Path, **fields) -> None:
    """Point carried take records at their new beat (and line); writing breaks the hard link to beats.prev-*."""
    for f in sorted(folder.glob("*.yaml")):
        data = yaml.safe_load(f.read_text(encoding="utf-8"))
        if isinstance(data, dict) and "take_id" in data:
            data.update(fields)
            atomic_write_text(f, yaml.safe_dump(data, sort_keys=False, allow_unicode=True))


def _yaml(mapping: dict) -> str:
    return yaml.safe_dump(dict(sorted(mapping.items())), sort_keys=False)


def _stage(project: StoryProject, stage: Path, stamp: str, carry: Carry, sound: SoundRemap | None,
           music: MusicRemap | None) -> list[Step]:
    root = project.root
    rel = lambda p: str(Path(p).relative_to(root))          # noqa: E731
    staged_beats = stage / "beats"
    staged_beats.mkdir()
    for b in carry.board.beats:
        if b.id in carry.image_dirs:
            dst = staged_beats / b.id / "images"
            journal.link_tree(project.beat_images_dir(carry.image_dirs[b.id]), dst)
            _rewrite_sidecars(dst, beat=b.id)
        for n in range(1, len(b.lines) + 1):
            if (b.id, n) in carry.line_dirs:
                o, m = carry.line_dirs[(b.id, n)]
                dst = staged_beats / b.id / "lines" / str(n)
                journal.link_tree(project.line_dir(o, m), dst)
                _rewrite_sidecars(dst, beat=b.id, line=n)
    steps = [Step("rename", "beats", f"beats.prev-{stamp}"), Step("rename", rel(staged_beats), "beats")]

    def replace(name: str, text: str, keep_prev: str | None) -> None:
        staged = stage / name.replace("/", "__")
        atomic_write_text(staged, text)
        if keep_prev:
            steps.append(Step("copy", name, keep_prev))
        steps.append(Step("replace", rel(staged), name))

    if music is not None:
        tmp = f"music/.renumber-{stamp}"
        steps += [Step("rename", f"music/{c}", f"music/.prev-{stamp}/{c}") for c in music.removed]
        if music.removed_picks:
            replace(f"music/.prev-{stamp}/picks.yaml", _yaml(music.removed_picks), None)
        steps += [Step("rename", f"music/{o}", f"{tmp}/{o}") for o, _ in music.renames]
        steps += [Step("rename", f"{tmp}/{o}", f"music/{n}") for o, n in music.renames]
        steps.append(Step("rmdir", tmp))
        replace("music.yaml", _dump(music.plan), "music.prev.yaml")
        if music.picks or (root / "music" / "picks.yaml").is_file():
            replace("music/picks.yaml", _yaml(music.picks), None)
    if sound is not None:
        steps += [Step("rename", f"sound/{c}", f"sound/.dropped-{stamp}/{c}") for c in sound.dropped]
        replace("sound.yaml", _dump(sound.plan), "sound.prev.yaml")
        if sound.picks or (root / "sound" / "picks.yaml").is_file():
            replace("sound/picks.yaml", _yaml(sound.picks), None)
    board = Storyboard.model_validate(carry.board.model_dump())
    replace("storyboard.yaml", _dump(board), "storyboard.prev.yaml")       # last: the commit point
    return steps


STAMPED = (journal.STAGE_PREFIX + "{}", "beats.prev-{}", "music/.prev-{}", "music/.renumber-{}", "sound/.dropped-{}")
ASIDE = {"music": ".prev-{}", "sound": ".dropped-{}"}     # where a stray cue folder in the way is moved


def _free_stamp(root: Path, stamp: str) -> str:
    """The stamp, with -2, -3… added until no folder this run names after it exists yet."""
    s, n = stamp, 1
    while any(os.path.lexists(root / p.format(s)) for p in STAMPED):
        n += 1
        s = f"{stamp}-{n}"
    return s


def _clear_way(root: Path, steps: list[Step], stamp: str) -> list[Step]:
    """Walk the steps as the journal will run them; a rename whose target already exists gets that target moved
    aside first when it is a stray cue folder under music/ or sound/, and is refused (before anything is journaled)
    otherwise."""
    present: dict[str, bool] = {}

    def exists(p: str) -> bool:
        return present[p] if p in present else os.path.lexists(root / p)

    out: list[Step] = []
    for step in steps:
        if step.op == "rename" and exists(step.src):
            if exists(step.dst):
                parent, _, name = step.dst.partition("/")
                aside = f"{parent}/{ASIDE[parent].format(stamp)}/{name}" if parent in ASIDE else ""
                if not aside or "/" in name or name.startswith(".") or exists(aside):
                    raise StoryError(f"cannot re-storyboard: {step.dst} is in the way — move it aside and run "
                                     "Storyboard again")
                out.append(Step("rename", step.dst, aside))
                present[aside] = True
            present[step.src], present[step.dst] = False, True
        out.append(step)
    return out


def _commit(project: StoryProject, carry: Carry, sound: SoundRemap | None, music: MusicRemap | None,
            snap: dict[str, bytes | None]) -> None:
    root = project.root
    stage = journal.new_stage(root, _free_stamp(root, datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")))
    stamp = stage.name.removeprefix(journal.STAGE_PREFIX)
    try:
        steps = _stage(project, stage, stamp, carry, sound, music)
        with _board_lock(root):
            if _snapshot(root) != snap:
                raise StoryError(CHANGED_WHILE)
            journal.write_journal(stage, _clear_way(root, steps, stamp))
            journal.run_journal(root, stage)
    except BaseException:
        if stage.exists() and not (stage / journal.JOURNAL).is_file():
            shutil.rmtree(stage, ignore_errors=True)
        raise
