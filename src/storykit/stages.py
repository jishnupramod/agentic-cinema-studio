"""The storykit pipeline as an ordered list of stages, each with a state and the command that moves it on.

Library only, and read-only: nothing here creates a file or folder. Built on `report.story_status` (so the counts
and `next_command` order are the ones `acs story status` shows) plus the checks each command makes before it works."""
from __future__ import annotations

from pathlib import Path

from filmkit import hf
from filmkit.audio.voices import list_auditions_at, load_voice_at
from filmkit.project import ProjectError
from filmkit.stages import NextStep, Stage, StageState

from .board import _takes_exist, overlay_problems
from .cast import needed_cast, sheet_ready, unknown_cast_ids, voice_ready
from .models import ImageTake, LineTake, SheetTake, Storyboard
from .music import plan as music_plan
from .music.plan import voiced_spans
from .music.takes import candidates as music_candidates
from .project import StoryError, StoryProject
from .report import Status, _NoClient, music_cue_states, sound_cue_states, story_status
from .publish.model import SHAPES, PublishPlan, beat_problem, load_publish, publish_path
from .script import ScriptProblem, parse_script, script_hash
from .sound import plan as sound_plan
from .sound.takes import candidates as sound_candidates
from .timeline import _picked_image

STORY_COMMANDS: tuple[str, ...] = (
    "acs story write", "acs story board", "acs story cast", "acs story voice",
    "acs story music", "acs story sound", "acs story images", "acs story render", "acs story export", "acs story publish",
)   # every command `stages` can emit — the studio maps each to a job

_IDS = ("write", "board", "cast", "voice", "music", "sound", "images", "render", "export", "publish")
_LABELS = {"write": "Write", "board": "Storyboard", "cast": "Cast", "voice": "Voice", "music": "Music",
           "sound": "Sound", "images": "Images", "render": "Render", "export": "Export", "publish": "Publish"}


def _stage(sid: str, state: StageState, detail: str, command: str | None = None) -> Stage:
    return Stage(sid, _LABELS[sid], state, detail, command if state == "ready" else None)


def _n(count: int, one: str, many: str | None = None) -> str:
    return f"{count} {one if count == 1 else (many or one + 's')}"


# --- write and board ---------------------------------------------------------

def _write(p: StoryProject) -> Stage:
    if not p.brief_path.is_file():
        return _stage("write", "off", "this story was made from a script")
    if p.script_path.is_file():
        return _stage("write", "done", "Script written")
    return _stage("write", "ready", "No script yet — write it from the brief", "acs story write")


def _board(p: StoryProject, board: Storyboard | None, st: Status) -> Stage:
    if st.reboard_pending:
        return _stage("board", "ready", "an interrupted re-storyboard — run Storyboard to finish it", "acs story board")
    if board is not None:
        if st.script_changed:
            return _stage("board", "ready", "The script changed — re-storyboarding keeps unchanged pictures and "
                          "voice lines", "acs story board")
        return _stage("board", "done", f"{_n(len(board.beats), 'beat')}")
    if not p.script_path.is_file():
        return _stage("board", "blocked", "No script yet")
    text = p.script_path.read_text(encoding="utf-8")
    if not text.strip():
        return _stage("board", "blocked", "Script is empty")
    try:
        parsed = parse_script(text, {cid: e.name for cid, e in p.cast().items()})
        problems = overlay_problems(parsed)
    except ScriptProblem as e:
        problems = e.problems
    except StoryError as e:
        return _stage("board", "blocked", str(e))
    if problems:
        return _stage("board", "blocked", "; ".join(f"line {n}: {msg}" for n, msg in problems))
    if _takes_exist(p):
        return _stage("board", "ready", "There is no storyboard but takes exist — they are kept in a "
                      "beats.prev folder", "acs story board")
    return _stage("board", "ready", "No storyboard yet", "acs story board")


# --- cast --------------------------------------------------------------------

def _cast(p: StoryProject, board: Storyboard, st: Status) -> Stage:
    if not st.cast_missing:
        return _stage("cast", "done", "every needed sheet and voice is approved")
    to_make: list[str] = []
    to_approve: list[str] = []
    try:
        cast = p.cast()
        need_sheets, need_voices = needed_cast(board, cast)
        for cid in need_sheets:
            if sheet_ready(p, cid) is None:
                continue
            takes = p.records(p.cast_dir(cid) / "sheets", SheetTake)
            (to_approve if any((p.cast_dir(cid) / "sheets" / t.file).is_file() for t in takes) else to_make
             ).append(f"{cid} sheet")
        for cid in need_voices:
            if voice_ready(p, cid) is None:
                continue
            spec = load_voice_at(p.voice_dir(cid))
            # a clone with no ref_text is made ready by `acs story cast` (it transcribes the reference)
            has_auditions = spec is not None and spec.source != "clone" and bool(list_auditions_at(p.voice_dir(cid)))
            (to_approve if has_auditions else to_make).append(f"{cid} voice")
    except (ProjectError, StoryError, ValueError) as e:
        return _stage("cast", "blocked", str(e))
    if to_make:
        return _stage("cast", "ready", f"to make: {', '.join(to_make)}", "acs story cast")
    if to_approve:
        return _stage("cast", "needs_you", f"approve: {', '.join(to_approve)}")
    return _stage("cast", "blocked", "; ".join(unknown_cast_ids(board, cast) or st.cast_missing))


# --- voice, music, sound, images ---------------------------------------------

def _flagged(names: list[str]) -> str:
    return f" · {len(names)} flagged by the check" if names else ""


def _voice(st: Status) -> Stage:
    if st.lines_picked >= st.lines_total:
        # a picked take that failed its check still counts as picked: `acs story voice` leaves it for you to
        # reroll or pick, so the pipeline moves on (the detail says so)
        return _stage("voice", "done",
                      f"{st.lines_picked} of {st.lines_total} lines voiced{_flagged(st.lines_needs_you)}")
    stale = f" · {len(st.lines_stale)} stale" if st.lines_stale else ""
    return _stage("voice", "ready", f"{st.lines_picked} of {st.lines_total} lines voiced{stale}", "acs story voice")


def _music(p: StoryProject, st: Status) -> Stage:
    if not st.music_enabled:
        return _stage("music", "off", "music is off")
    try:
        plan = music_plan.load_plan(p)
        if plan is not None:
            spans = voiced_spans(p)
            missing = music_plan.missing_spans(plan, spans)
            problems = [x for x in music_plan.plan_problems(plan, spans) if "has no chapter" in x]
            if problems:
                return _stage("music", "blocked", "\n".join(problems))
            if missing:
                return _stage("music", "ready", f"plan music for {_n(len(missing), 'new chapter')}",
                              "acs story music")
    except StoryError as e:
        return _stage("music", "blocked", str(e))
    if plan is None:
        return _stage("music", "ready", "No music yet", "acs story music")
    detail = f"{st.music_picked} of {st.music_total} chapters have music{_flagged(st.music_needs_you)}"
    if st.music_picked >= st.music_total:
        return _stage("music", "done", detail)
    # music and sound are made as candidates and picked by `acs story approve`: a cue with a usable candidate
    # (current inputs, long enough for its span) is waiting for you, any other needs `acs story music`
    template = p.story.music.template
    waiting, missing = [], []
    for span, cue, state in music_cue_states(p):
        if state in ("fresh", "needs_you", "own"):
            continue
        has = cue is not None and bool(music_candidates(p, cue, template, span))
        (waiting if has else missing).append(span.id)
    if missing or not waiting:
        return _stage("music", "ready", detail, "acs story music")
    return _stage("music", "needs_you", f"{detail} · approve a take for: {', '.join(waiting)}")


def _sound(p: StoryProject, board: Storyboard, st: Status) -> Stage:
    """Sound waiting to be made (or blocked on sound.yaml) is skipped, not failed, while Stable Audio isn't ready on
    this Mac: a story still renders with narration and music."""
    if not st.sound_enabled:
        return _stage("sound", "off", "sound is off")
    stage = _sound_work(p, board, st)
    if stage.state in ("ready", "blocked"):
        reason = hf.sound_ready(p.story.sound.runtime)
        if reason:
            return Stage("sound", _LABELS["sound"], "off", hf.skipped_line(reason), None, skipped=True)
    return stage


def _sound_work(p: StoryProject, board: Storyboard, st: Status) -> Stage:
    try:
        plan = sound_plan.load_plan(p)
        if plan is not None:
            problems = sound_plan.plan_problems(plan, board)
            if problems:
                return _stage("sound", "blocked", sound_plan.problems_message(problems))
    except StoryError as e:
        return _stage("sound", "blocked", str(e))
    if plan is None:
        return _stage("sound", "ready", "No sound yet", "acs story sound")
    if st.sound_unplanned:
        return _stage("sound", "ready", f"plan sound for {_n(st.sound_unplanned, 'new beat')}", "acs story sound")
    detail = f"{st.sound_picked} of {st.sound_total} cues have sound{_flagged(st.sound_needs_you)}"
    if st.sound_picked >= st.sound_total:
        return _stage("sound", "done", detail)
    waiting, missing = [], []
    for cue, state in sound_cue_states(p):
        if state in ("fresh", "needs_you"):
            continue
        (waiting if sound_candidates(p, cue) else missing).append(cue.id)
    if missing or not waiting:
        return _stage("sound", "ready", detail, "acs story sound")
    return _stage("sound", "needs_you", f"{detail} · approve a take for: {', '.join(waiting)}")


def _images(st: Status) -> Stage:
    detail = f"{st.images_picked} of {st.images_total} images made{_flagged(st.images_needs_you)}"
    if st.images_picked >= st.images_total:
        return _stage("images", "done", detail)
    stale = f" · {len(st.images_stale)} stale" if st.images_stale else ""
    return _stage("images", "ready", detail + stale, "acs story images")


# --- render, export and publish ---------------------------------------------

def _mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime if path.is_file() else 0.0
    except OSError:
        return 0.0


def _newest_pick_mtime(p: StoryProject) -> float:
    """The newest mtime among everything a render is built from that a pick or setting change edits: story.yaml,
    storyboard.yaml (line, image and move picks), each picked line and image record, music.yaml, sound.yaml,
    both picks.yaml files, each picked music and sound record and any own music file (0.0 when none exist)."""
    paths: list[Path] = [p.root / "story.yaml", p.storyboard_path, music_plan.plan_path(p),
                         music_plan.picks_path(p), sound_plan.plan_path(p), sound_plan.picks_path(p)]
    try:
        board = p.storyboard()
    except StoryError:
        board = None
    for beat in board.beats if board else []:
        for n, line in enumerate(beat.lines, 1):
            if line.take:
                paths.append(p.line_dir(beat.id, n) / f"{line.take}.yaml")
        if beat.image:
            paths.append(p.beat_images_dir(beat.id) / f"{beat.image}.yaml")
    for plan_mod, base in ((music_plan, "music"), (sound_plan, "sound")):
        try:
            picks = plan_mod.load_picks(p)
        except StoryError:
            continue
        paths += [p.root / base / cue / f"{take}.yaml" for cue, take in picks.items()]
    music_dir = p.root / "music"
    if music_dir.is_dir():
        paths += [f for f in music_dir.glob("*/own.*") if f.is_file()]
    return max((_mtime(x) for x in paths), default=0.0)


def _render(p: StoryProject, voice: Stage, images: Stage) -> Stage:
    waiting = [n for n, s in (("voice", voice), ("images", images)) if s.state != "done"]
    if waiting:
        return _stage("render", "blocked", f"waiting for {' and '.join(waiting)}")
    mp4 = p.export_dir / "story.mp4"
    if mp4.is_file() and mp4.stat().st_mtime >= _newest_pick_mtime(p):
        return _stage("render", "done", "Video is up to date")
    detail = "Video is out of date" if mp4.is_file() else "No video yet"
    return _stage("render", "ready", detail, "acs story render")


def _export(p: StoryProject, render: Stage) -> Stage:
    if render.state != "done":
        return _stage("export", "blocked", "waiting for render")
    folder = p.export_dir / "resolve"
    files = [f for f in folder.rglob("*") if f.is_file()] if folder.is_dir() else []
    mp4 = p.export_dir / "story.mp4"
    if files and max(f.stat().st_mtime for f in files) >= mp4.stat().st_mtime:
        return _stage("export", "done", "Exported for Resolve")
    detail = "Resolve export is out of date" if files else "Not exported for Resolve yet"
    return _stage("export", "ready", detail, "acs story export")


def kit_is_fresh(p: StoryProject) -> bool:
    """True when export/publish/kit.md exists and is at least as new as everything it is built from: publish.yaml,
    sources.md and the picks (not story.mp4)."""
    kit = p.export_dir / "publish" / "kit.md"
    newest = max(_mtime(publish_path(p)), _mtime(p.sources_path), _newest_pick_mtime(p))
    return kit.is_file() and newest <= _mtime(kit)


def thumbnail_problems(p: StoryProject, board: Storyboard, plan: PublishPlan) -> list[str | None]:
    """Per thumbnail, why the build can't draw it from its beat (the beat is gone or has no chosen picture)."""
    pictures = {b.id: _picked_image(p, b) if b.kind == "image" else None for b in board.beats}
    return [beat_problem(n, t.beat, pictures) for n, t in enumerate(plan.thumbnails, 1)]


def _publish(p: StoryProject, board: Storyboard, render: Stage) -> Stage:
    if render.state != "done":
        return _stage("publish", "blocked", "waiting for render")
    kit = p.export_dir / "publish" / "kit.md"
    try:
        plan = load_publish(p)
    except StoryError as e:
        return _stage("publish", "blocked", str(e))
    if plan is not None:
        problems = [x for x in thumbnail_problems(p, board, plan) if x]
        if problems:                  # e.g. a re-storyboard dropped a thumbnail's beat: every build would fail
            return _stage("publish", "needs_you", "; ".join(problems))
    if plan is None or not kit.is_file():
        return _stage("publish", "ready", "no publish kit yet", "acs story publish")
    current = script_hash(p.script_path.read_text(encoding="utf-8")) if p.script_path.is_file() else ""
    note = (" · the script changed since this was drafted — redraft?"
            if plan.drafted_from and plan.drafted_from != current else "")
    if not kit_is_fresh(p):
        return _stage("publish", "ready", "the kit is out of date" + note, "acs story publish")
    flagged = [f"{shape} {n} — {t.reason_of(shape)}" for n, t in enumerate(plan.thumbnails, 1)
               for shape in SHAPES if t.status_of(shape) == "needs_you"]
    if flagged:
        return _stage("publish", "needs_you", f"approve or redo: {'; '.join(flagged)}" + note)
    return _stage("publish", "done", "kit ready" + note)


# --- the pipeline ------------------------------------------------------------

def _all_blocked(first: list[Stage], why: str) -> list[Stage]:
    return first + [_stage(sid, "blocked", why) for sid in _IDS[len(first):]]


def stages(project: StoryProject) -> list[Stage]:
    write = _write(project)
    try:
        board = project.storyboard()
        st = story_status(project, client=_NoClient())
    except StoryError as e:
        return _all_blocked([write, _stage("board", "blocked", str(e))], "waiting for the storyboard")
    board_stage = _board(project, board, st)
    if board is None or board_stage.state != "done":
        return _all_blocked([write, board_stage], "waiting for the storyboard")
    cast = _cast(project, board, st)
    if cast.state != "done":
        return _all_blocked([write, board_stage, cast], "waiting for cast")
    voice = _voice(st)
    music = _stage("music", "blocked", "waiting for voice") if voice.state != "done" else _music(project, st)
    sound = (_stage("sound", "blocked", "waiting for voice") if voice.state != "done"
             else _sound(project, board, st))
    images = _images(st)
    render = _render(project, voice, images)
    return [write, board_stage, cast, voice, music, sound, images, render, _export(project, render),
            _publish(project, board, render)]


def next_step(project: StoryProject) -> NextStep:
    for stage in stages(project):
        if stage.state in ("done", "off"):
            continue
        if stage.state == "ready":
            return NextStep(stage.id, stage.command, stage.detail, False)
        if stage.state == "needs_you":
            return NextStep(stage.id, None, stage.detail, True)
        return NextStep(stage.id, None, stage.detail, False)
    return NextStep(None, None, "all done", False)
