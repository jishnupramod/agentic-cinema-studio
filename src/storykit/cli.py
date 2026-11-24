from __future__ import annotations

from filmkit.env import env_flag, env_value
from filmkit.hints import hint, print_hint

import re
from pathlib import Path
from typing import Annotated, NoReturn, Optional

import typer
from typer.core import TyperCommand
from rich.console import Console
from rich.markup import escape
from rich.progress import BarColumn, Progress, TaskProgressColumn, TimeRemainingColumn
from rich.table import Table

from filmkit.audio import engines
from filmkit.audio.backend import VoiceBackend, VoiceError
from filmkit.audio.sfx import FakeSoundBackend, SoundBackend, StableAudioBackend
from filmkit.audio.voices import approve_audition_at, load_voice_at, transcribe_reference_at
from filmkit.backends.comfy import ComfyBackend
from filmkit.backends.fake import FakeBackend
from filmkit.backends import BackendError
from filmkit.brain import BrainError
from filmkit.brain.runner import ClaudeRunner
from filmkit.brain.voices import ClaudeVoiceDrafter, FakeVoiceDrafter
from filmkit.comfy.client import ComfyClient
from filmkit.comfy.templates import BUILTIN_DIR
from filmkit.editcore import EditBroken
from filmkit.media import MediaError
from filmkit.project import ProjectError

from .auto import Brains, run_auto
from .board import BoardProblem
from .reboard import board_story
from .brain.boarder import ClaudeBoarder, FakeBoarder
from .brain.writer import ClaudeWriter, FakeWriter, run_write, target_words
from .brain.sheet_pick import ClaudeSheetPicker, FakeSheetPicker
from .brain.image_check import ClaudeImageChecker, FakeImageChecker
from .brain.publish import ClaudePublisher, FakePublisher, draft_publish
from .brain.thumbs import ClaudeThumbChecker, FakeThumbChecker
from .images import UNREACHABLE, draw_beat, image_problems, pick_image, run_images
from .cast import (STORY_HINTS, approve_sheet, audition_voice, blank_descriptions, draft_voice_specs, make_sheets,
                   needed_cast, revoice_story, sheet_ready, voice_ready)
from .models import LineTake
from .project import StoryError, StoryProject
from .voice import LineOutcome, pick_line, run_voice, speak_line, voice_problems
from .script import ScriptProblem
from .scaffold import new_story
from .report import render_all, stale_picks, story_status
from .brain.music_plan import ClaudeMusicPlanner, FakeMusicPlanner, chapter_texts, plan_missing
from .music.backend import ComfyMusicBackend, FakeMusicBackend, MusicBackend
from .music.cli_view import approve_hints, candidate_lines, music_table
from .music.plan import load_plan, missing_spans, voiced_spans, plan_problems, write_plan_if_absent
from .music.takes import approve_music, music_problems, run_music
from .brain.sound_plan import ClaudeSoundPlanner, FakeSoundPlanner, draft_plan, plan_new_beats
from .sound import plan as sound_plan
from .sound.cli_view import approve_hints as sound_approve_hints
from .sound.cli_view import candidate_lines as sound_candidate_lines
from .sound.cli_view import sound_table
from .sound.takes import approve_sound, run_sound, sound_problems
from .publish import gpu as publish_gpu
from .publish.build import build_kit
from .publish.model import load_publish, save_publish

console = Console()

app = typer.Typer(no_args_is_help=True, add_completion=False,
                  help="Turn a script into a narrated still-image video.")

ProjectOpt = Annotated[Path, typer.Option("--project", "-p", help="Story project folder")]


def _runner(p: StoryProject) -> ClaudeRunner:
    return ClaudeRunner(model=p.story.brain.model, timeout_s=p.story.brain.timeout_s,
                        log_dir=p.root / "logs/brain", add_dirs=[p.root], effort=p.story.brain.effort)


def _fail(message: str, code: int = 2) -> NoReturn:
    console.print(f"[red]{escape(message)}[/red]")
    raise typer.Exit(code)


def _load(project_opt: Path) -> StoryProject:
    if not (Path(project_opt) / "story.yaml").is_file():
        _fail("No story here. Run it inside a story folder or pass -p FOLDER.")
    try:
        return StoryProject.load(project_opt)
    except StoryError as e:
        _fail(str(e))


@app.callback()
def _root() -> None:
    """Turn a script into a narrated still-image video."""


def _title_from_topic(topic: str, limit: int = 60) -> str:
    """The topic's first line, cut to `limit` characters on a word boundary."""
    line = next((ln.strip() for ln in topic.splitlines() if ln.strip()), "")
    if len(line) <= limit:
        return line
    cut = line[:limit + 1]
    return (cut.rsplit(" ", 1)[0] if " " in cut else line[:limit]).rstrip(" ,;:-")


@app.command("new")
def new(
    directory: Annotated[str, typer.Argument(help="Name or folder to create (a bare name goes in your projects folder)")],
    topic: Annotated[Optional[str], typer.Option("--topic", help="What the story is about")] = None,
    script: Annotated[Optional[Path], typer.Option("--script", help="An existing script file")] = None,
    title: Annotated[Optional[str], typer.Option("--title", help="Story title (default: the topic's first line, or the folder name)")] = None,
    aspect: Annotated[str, typer.Option("--aspect", help="16:9 or 9:16")] = "16:9",
    minutes: Annotated[float, typer.Option("--minutes", help="Target length in minutes")] = 5,
    style: Annotated[str, typer.Option("--style", help="Visual style sentence")] = "",
    no_music: Annotated[bool, typer.Option("--no-music", help="Turn music off")] = False,
    no_sound: Annotated[bool, typer.Option("--no-sound", help="Turn ambience and effects off")] = False,
) -> None:
    """Create a story project from a topic or an existing script."""
    if aspect not in ("16:9", "9:16"):
        _fail(f"--aspect must be 16:9 or 9:16, not '{aspect}'")
    from filmkit.settings import load_settings, place_new
    directory = place_new(directory, "story", Path.cwd(), load_settings()[0])
    if title is None:
        title = _title_from_topic(topic) if topic and topic.strip() else \
            directory.resolve().name.replace("-", " ").replace("_", " ").title()
    try:
        root = new_story(directory, title=title, topic=topic, script=script, aspect=aspect,
                         minutes=minutes, style=style, music=not no_music, sound=not no_sound)
    except StoryError as e:
        _fail(str(e))
    console.print(f"created {root}")
    print_hint(console, "next: " + hint(f"acs story {'write' if topic is not None else 'board'}", root))


@app.command("write")
def write(
    project: ProjectOpt = Path("."),
    force: Annotated[bool, typer.Option("--force", help="Replace script.md (the old one is kept as script.prev.md)")] = False,
) -> None:
    """Topic mode: research the brief on the web and write script.md and sources.md."""
    p = _load(project)
    if env_flag("FAKE_BRAIN"):
        writer, runner = FakeWriter(), None
    else:
        runner = _runner(p)
        writer = ClaudeWriter(runner)
    try:
        result = run_write(p, writer, force=force)
    except StoryError as e:
        _fail(str(e))
    except BrainError as e:
        _fail(e.message, code=1)
    finally:
        if runner is not None:
            p.log_usage("write", runner.stats)
    parsed = result.parsed
    chapters = sum(1 for u in parsed.units if u.kind == "chapter")
    sources = len(result.sources)
    console.print(f"{parsed.speech_words()} words (target {target_words(p.story)}), "
                  f"{chapters} chapters, {sources} sources")
    if runner is not None:
        s = runner.stats
        console.print(f"brain: {s.calls} calls, {s.seconds:.0f}s, ${s.cost_usd:.2f}")
    print_hint(console, "next: " + hint("acs story board", p.root))


@app.command("board")
def board(
    project: ProjectOpt = Path("."),
    pace: Annotated[Optional[str], typer.Option("--pace", help="sparse, normal or dense (this run only)")] = None,
    fresh: Annotated[bool, typer.Option("--fresh", help="Redraw everything: the old beats/ moves to "
                                        "beats.prev-<time>/")] = False,
    force: Annotated[bool, typer.Option("--force", hidden=True, help="Same as --fresh")] = False,
) -> None:
    """Group the script into image and card beats. After a script edit, keep the chapters, pictures and voice lines
    the edit didn't touch."""
    if pace is not None and pace not in ("sparse", "normal", "dense"):
        _fail(f"--pace must be sparse, normal or dense, not '{pace}'")
    p = _load(project)
    if env_flag("FAKE_BRAIN"):
        boarder, runner = FakeBoarder(), None
    else:
        runner = _runner(p)
        boarder = ClaudeBoarder(runner)
    before = set(p.cast())
    try:
        result = board_story(p, boarder, pace=pace, fresh=fresh or force)
    except ScriptProblem as e:
        _fail("\n".join(f"line {n}: {msg}" for n, msg in e.problems))
    except BoardProblem as e:
        _fail("the brain's storyboard broke these rules:\n" + "\n".join(f"- {m}" for m in e.problems), code=1)
    except StoryError as e:
        _fail(str(e))
    except BrainError as e:
        _fail(e.message, code=1)
    if runner is not None:
        p.log_usage("board", runner.stats)
    console.print(escape(result.summary()))
    if result.mode in ("unchanged", "finished"):
        return
    beats = result.board.beats
    images = sum(1 for b in beats if b.kind == "image")
    words = sum(len(ln.text.split()) for b in beats for ln in b.lines)
    table = Table(show_header=False)
    for label, value in (("beats", len(beats)), ("image beats", images),
                         ("cards", len(beats) - images), ("words", words),
                         ("est. minutes", f"{words / 150:.1f}")):
        table.add_row(label, str(value))
    console.print(table)
    new = {cid: e for cid, e in p.cast().items() if cid not in before}
    for cid, e in new.items():
        console.print(f"new cast: {escape(cid)} ({e.kind}) {escape(e.name)}")
    nxt = "status" if result.mode == "keep" else "cast"
    print_hint(console, "next: " + hint(f"acs story {nxt}", p.root))


def make_image_backend(project: StoryProject):
    if env_flag("FAKE"):
        return FakeBackend()
    story = project.story
    return ComfyBackend(ComfyClient(story.comfy_url, timeout_s=story.job_timeout_s, config_name="story.yaml"),
                        [project.root / "workflows", BUILTIN_DIR])


def make_voice_backend(project: StoryProject) -> VoiceBackend:
    return engines.make_voice_backend(project.story.voice)


def _make_music_backend(p: StoryProject) -> MusicBackend:
    if env_flag("FAKE"):
        return FakeMusicBackend()
    story = p.story
    return ComfyMusicBackend(ComfyClient(story.comfy_url, timeout_s=story.job_timeout_s, config_name="story.yaml"),
                             [p.root / "workflows", BUILTIN_DIR])


def _make_sound_backend(p: StoryProject) -> SoundBackend:
    if env_flag("FAKE") or env_flag("FAKE_SOUND"):
        return FakeSoundBackend()
    cfg = p.story.sound
    return StableAudioBackend(cfg.runtime, cfg.model, cfg.timeout_s)


@app.command("cast")
def cast(
    ids: Annotated[Optional[list[str]], typer.Argument(help="Cast ids (default: everything not yet ready)")] = None,
    project: ProjectOpt = Path("."),
    sheets: Annotated[bool, typer.Option("--sheets/--no-sheets", help="Draw reference sheets")] = True,
    voices: Annotated[bool, typer.Option("--voices/--no-voices", help="Draft and audition voices")] = True,
    count: Annotated[Optional[int], typer.Option("--count", min=1, help="Candidates per entry")] = None,
) -> None:
    """Draw reference sheets and audition voices for the cast; approve the ones you like."""
    p = _load(project)
    board = p.storyboard()
    if board is None:
        _fail("no storyboard — run acs story board")
    entries = p.cast()
    for cid in blank_descriptions(entries):
        console.print(f"[yellow]{escape(cid)}: no description — sheets will be generic; "
                      f"add one in cast/{escape(cid)}/cast.yaml[/yellow]")
    need_sheets, need_voices = needed_cast(board, entries)
    try:
        if ids:
            unknown = [c for c in ids if c not in entries]
            if unknown:
                _fail(f"unknown cast id '{unknown[0]}' — known: {', '.join(sorted(entries)) or '(none)'}")
            sheet_ids = [c for c in ids if entries[c].kind != "voice"]
            voice_ids = [c for c in ids if entries[c].kind != "place"]
        else:
            sheet_ids = [c for c in need_sheets if sheet_ready(p, c)]
            voice_ids = [c for c in need_voices if voice_ready(p, c)]
    except ProjectError as e:
        _fail(str(e))
    if not sheets:
        sheet_ids = []
    if not voices:
        voice_ids = []
    if not sheet_ids and not voice_ids:
        console.print("nothing to do — every needed sheet and voice is approved")
        return

    approve_cmds: list[str] = []
    root = escape(str(p.root))
    if sheet_ids:
        backend = make_image_backend(p)
        problems = backend.check([p.story.images.template])
        if problems:
            _fail("\n".join(pr.message for pr in problems))
        n = count or p.story.images.sheet_candidates
        for cid in sheet_ids:
            try:
                takes = make_sheets(p, backend, cid, count=n)
            except BackendError as e:
                _fail(f"{cid}: {e}", code=1)
            except StoryError as e:
                _fail(str(e))
            for t in takes:
                console.print(f"{escape(cid)} {t.take_id}: {escape(str(p.cast_dir(cid) / 'sheets' / t.file))}")
            approve_cmds.append(hint(f"acs story approve sheet {cid} <take>", root))

    if voice_ids:
        vbackend = make_voice_backend(p)
        try:
            vbackend.check(p.story.voice.engine)
        except VoiceError as e:
            _fail(e.message, code=2 if e.fatal else 1)
        try:
            missing = [c for c in voice_ids if load_voice_at(p.voice_dir(c)) is None]
        except ProjectError as e:
            _fail(str(e))
        if missing:
            if env_flag("FAKE_BRAIN"):
                drafter, runner = FakeVoiceDrafter(), None
            else:
                runner = _runner(p)
                drafter = ClaudeVoiceDrafter(runner)
            try:
                written = draft_voice_specs(p, drafter, missing)
            except BrainError as e:
                _fail(e.message, code=1)
            except StoryError as e:
                _fail(str(e))
            if runner is not None:
                p.log_usage("cast", runner.stats)
            for cid in written:
                console.print(f"drafted voice for {escape(cid)}")
        n = count or p.story.voice.candidates
        for cid in voice_ids:
            try:
                spec = load_voice_at(p.voice_dir(cid))
                if spec is not None and spec.source == "clone":
                    if spec.ref_text and not ids:
                        continue
                    if not spec.ref_text:
                        spec = transcribe_reference_at(p.voice_dir(cid), cid, vbackend,
                                                       p.story.voice.model_copy(
                                                           update={"language": p.story.voice_language()}))
                        console.print(f'{escape(cid)}: ref_text = "{escape(spec.ref_text)}"')
                    else:
                        console.print(f"{escape(cid)}: uses your recording; nothing to audition")
                    continue
                records = audition_voice(p, vbackend, cid, count=n)
            except (ValueError, ProjectError, StoryError) as e:
                console.print(f"[yellow]skipped[/yellow] {escape(cid)}: {escape(str(e))}")
                continue
            except VoiceError as e:
                _fail(e.message, code=2 if e.fatal else 1)
            for r in records:
                verdict = r.verdict or "unchecked"
                extra = f" — {'; '.join(r.reasons)}" if r.reasons else ""
                path = p.voice_dir(cid) / "auditions" / r.file
                console.print(f"{escape(cid)} {r.audition_id}: {escape(str(path))} {verdict}{escape(extra)}")
            approve_cmds.append(hint(f"acs story approve voice {cid} <audition>", root))

    for c in approve_cmds:
        print_hint(console, f"next: {c}")


@app.command("revoice")
def revoice_cmd(
    project: ProjectOpt = Path("."),
    engine: Annotated[str, typer.Option("--engine", help="Voice engine: qwen3 or voicestudio:<engine>")] = "qwen3",
) -> None:
    """Switch the narration to another voice engine: designed voices are set aside (kept in cast/<id>/
    voice.prev-*) to be designed again; recorded voices are kept. Existing line takes then count as stale."""
    p = _load(project)
    try:
        engines.parse_engine(engine)
        ids = revoice_story(p, engine)
    except (ValueError, StoryError, ProjectError, EditBroken) as e:
        _fail(str(e), code=1)
    console.print(f"re-voicing with {escape(engine)}: set aside {escape(', '.join(ids) or 'nothing')} — next: "
                  f"acs story cast, approve the voices, then acs story make (or acs story auto)")


approve_app = typer.Typer(no_args_is_help=True, add_completion=False,
                          help="Approve a reference sheet, a voice, a music take or a sound take.")
app.add_typer(approve_app, name="approve")


@approve_app.command("sheet")
def approve_sheet_cmd(cid: str, take: str, project: ProjectOpt = Path(".")) -> None:
    """Make a sheet take the approved reference sheet for a character or place."""
    p = _load(project)
    try:
        approve_sheet(p, cid, take)
    except StoryError as e:
        _fail(str(e))
    console.print(f"[green]{escape(cid)}: approved {escape(take)} as the reference sheet[/green]")


@approve_app.command("voice")
def approve_voice_cmd(
    cid: str,
    audition: str,
    project: ProjectOpt = Path("."),
    force: Annotated[bool, typer.Option("--force", help="Approve even though the audition failed its check")] = False,
    replace_reference: Annotated[bool, typer.Option(
        "--replace-reference", help="Replace reference.wav even when it is your own recording")] = False,
) -> None:
    """Make an audition the approved voice for a speaker."""
    p = _load(project)
    entry = p.cast().get(cid)
    if entry is None or entry.kind == "place":
        _fail(f"'{cid}' is not a character or the narrator in this story")
    try:
        approve_audition_at(p.voice_dir(cid), cid, audition, replace_reference=replace_reference,
                            force=force, hints=STORY_HINTS)
    except (ValueError, ProjectError) as e:
        _fail(str(e))
    console.print(f"[green]{escape(cid)}: approved {escape(audition)} as the voice[/green]")


@approve_app.command("music")
def approve_music_cmd(
    cue: str,
    take: str,
    project: ProjectOpt = Path("."),
    force: Annotated[bool, typer.Option("--force", help="Approve even though the take failed its check or is too short")] = False,
) -> None:
    """Make a music take the chosen music for a chapter's cue."""
    p = _load(project)
    try:
        approve_music(p, cue, take, force=force)
    except (ValueError, StoryError) as e:
        _fail(str(e))
    console.print(f"[green]{escape(cue)}: approved {escape(take)} as the music[/green]")


@approve_app.command("sound")
def approve_sound_cmd(
    cue: str,
    take: str,
    project: ProjectOpt = Path("."),
    force: Annotated[bool, typer.Option("--force", help="Approve even though the take failed its check")] = False,
) -> None:
    """Make a sound take the chosen sound for an ambience or effect cue."""
    p = _load(project)
    try:
        approve_sound(p, cue, take, force=force)
    except ValueError as e:
        _fail(f"{e} — use --force to approve it anyway")
    except StoryError as e:
        _fail(str(e))
    console.print(f"[green]{escape(cue)}: approved {escape(take)} as the sound[/green]")


def _make_checker(p: StoryProject, enabled: bool):
    """Returns (checker, runner); checker is None when checking is off."""
    if not enabled or not p.story.images.check:
        return None, None
    if env_flag("FAKE_BRAIN"):
        fail = env_value("FAKE_BRAIN_FAIL")
        return FakeImageChecker(fail_first={fail} if fail else set()), None
    runner = _runner(p)
    return ClaudeImageChecker(runner, p.story.images.review_px), runner


@app.command("images")
def images(
    project: ProjectOpt = Path("."),
    beat: Annotated[Optional[list[str]], typer.Option("--beat", help="Only this beat (repeatable)")] = None,
    no_check: Annotated[bool, typer.Option("--no-check", help="Skip the brain's check of each image")] = False,
) -> None:
    """Draw every image beat with the cast sheets as references, check it and retake within a budget."""
    p = _load(project)
    backend = make_image_backend(p)
    try:
        problems = image_problems(p, backend, p.story)
    except StoryError as e:
        _fail(str(e))
    if problems:
        _fail("\n".join(problems))
    checker, runner = _make_checker(p, not no_check)
    try:
        outcomes = run_images(p, backend, checker, beat or None)
    except BackendError as e:
        _fail(str(e), code=2 if str(e).startswith(UNREACHABLE) else 1)
    except StoryError as e:
        _fail(str(e))
    except BrainError as e:
        _fail(e.message, code=1)
    finally:
        if runner is not None:
            p.log_usage("images", runner.stats)
    table = Table("beat", "picked", "flag", "takes made", "note")
    for o in outcomes:
        table.add_row(o.beat_id, o.picked or "-", o.flag, str(o.takes_made), escape(o.note))
    console.print(table)
    made = sum(o.takes_made for o in outcomes)
    flags = {f: sum(1 for o in outcomes if o.flag == f) for f in ("ok", "needs_you", "failed", "skipped")}
    console.print(f"{len(outcomes)} beats, {made} takes drawn — "
                  + ", ".join(f"{n} {f}" for f, n in flags.items() if n))
    if runner is not None:
        s = runner.stats
        console.print(f"brain: {s.calls} calls, {s.seconds:.0f}s, ${s.cost_usd:.2f}")
    if flags["needs_you"] or flags["failed"]:
        console.print("next: look at the flagged beats, then acs story reroll BEAT --image or acs story pick BEAT TAKE")


@app.command("voice")
def voice(
    project: ProjectOpt = Path("."),
    beat: Annotated[Optional[list[str]], typer.Option("--beat", help="Only this beat (repeatable)")] = None,
) -> None:
    """Speak every line with its speaker's approved voice, check it and retake within a budget."""
    p = _load(project)
    backend = make_voice_backend(p)
    try:
        problems = voice_problems(p, backend)
    except VoiceError as e:
        _fail(e.message, code=2 if e.fatal else 1)
    except (StoryError, ProjectError) as e:
        _fail(str(e))
    if problems:
        _fail("\n".join(problems))
    board = p.storyboard()
    if beat:
        for bid in beat:
            if not any(b.id == bid for b in board.beats):
                _fail(f"no beat '{bid}'")
    ids = list(beat) if beat else [b.id for b in board.beats]
    outcomes: list[LineOutcome] = []
    fatal: VoiceError | None = None
    try:
        for bid in ids:
            n_lines = len(next(b for b in board.beats if b.id == bid).lines)
            for n in range(1, n_lines + 1):
                outcomes.append(speak_line(p, backend, bid, n))
    except VoiceError as e:
        fatal = e
    except (StoryError, ProjectError) as e:
        _fail(str(e))
    table = Table("beat", "line", "picked", "flag", "takes made", "note")
    for o in outcomes:
        table.add_row(o.beat_id, str(o.line), o.picked or "-", o.flag, str(o.takes_made), escape(o.note))
    console.print(table)
    total = 0.0
    for o in outcomes:
        if not o.picked:
            continue
        t = next((t for t in p.records(p.line_dir(o.beat_id, o.line), LineTake) if t.take_id == o.picked), None)
        if t is not None and t.duration:
            total += t.duration
    made = sum(o.takes_made for o in outcomes)
    flags = {f: sum(1 for o in outcomes if o.flag == f) for f in ("ok", "needs_you", "failed", "skipped")}
    console.print(f"{len(outcomes)} lines, {made} takes made — "
                  + ", ".join(f"{n} {f}" for f, n in flags.items() if n))
    console.print(f"{total / 60:.1f} minutes spoken")
    if fatal is not None:
        _fail(fatal.message, code=2 if fatal.fatal else 1)
    if flags["needs_you"] or flags["failed"]:
        console.print("next: look at the flagged lines, then acs story reroll BEAT --line N or "
                      "acs story pick BEAT TAKE --line N")


def _music_run(p: StoryProject, cue_ids: list[str] | None, *, force_new: bool = False,
               attempts_max: int | None = None) -> None:
    """Draft music.yaml if absent, then make candidates; prints the table, bed paths and approve hints."""
    cfg = p.story.music
    if not cfg.enabled:
        console.print("music is off in story.yaml")
        return
    try:
        spans = voiced_spans(p)
    except StoryError:
        _fail("voice the lines first — run acs story voice")
    runner = None
    try:
        if load_plan(p) is None:
            if env_flag("FAKE_BRAIN"):
                planner = FakeMusicPlanner()
            else:
                runner = _runner(p)
                planner = ClaudeMusicPlanner(runner)
            write_plan_if_absent(p, planner.plan(p.story, chapter_texts(p, spans)))
            console.print(f"drafted {escape(str(p.root / 'music.yaml'))} — edit it if you like, then rerun")
        else:
            if env_flag("FAKE_BRAIN"):
                planner = FakeMusicPlanner()
            elif missing_spans(load_plan(p), spans):
                runner = _runner(p)
                planner = ClaudeMusicPlanner(runner)
            else:
                planner = None
            added = plan_missing(p, planner, spans) if planner is not None else []
            if added:
                console.print(f"planned music for the new chapters: {', '.join(added)}")
        plan = load_plan(p)
        problems = plan_problems(plan, spans)
        if problems:
            _fail("\n".join(problems))
        backend, voice_backend = _make_music_backend(p), make_voice_backend(p)
        problems = music_problems(p, backend, voice_backend, cfg)
        if problems:
            _fail("\n".join(problems))
        outcomes = run_music(p, backend, voice_backend, cue_ids=cue_ids, force_new=force_new,
                              attempts_max=attempts_max)
    except (BackendError, VoiceError) as e:
        _fail(getattr(e, "message", str(e)), code=2 if getattr(e, "fatal", True) else 1)
    except BrainError as e:
        _fail(e.message, code=1)
    except (StoryError, ProjectError) as e:
        _fail(str(e))
    finally:
        if runner is not None:
            p.log_usage("music", runner.stats)
    by_span, cues = {s.id: s for s in spans}, {c.id: c for c in plan.cues}
    console.print(music_table(outcomes, by_span, {c.id: c.chapter for c in plan.cues}))
    for line in candidate_lines(p, outcomes, by_span, cues):
        console.print(escape(line), soft_wrap=True)
    for line in approve_hints(p, outcomes, by_span, cues):
        console.print(escape(line), soft_wrap=True)


@app.command("music")
def music(
    project: ProjectOpt = Path("."),
    cue: Annotated[Optional[list[str]], typer.Option("--cue", help="Only this cue (repeatable)")] = None,
) -> None:
    """Draft the music plan, make music candidates for each chapter and show them to listen to."""
    _music_run(_load(project), list(cue) if cue else None)


def _sound_run(p: StoryProject, cue_ids: list[str] | None, *, force_new: bool = False,
               attempts_max: int | None = None) -> None:
    """Draft sound.yaml if absent (and stop), else make candidates; prints the table, files and approve hints."""
    if not p.story.sound.enabled:
        console.print("sound is off in story.yaml")
        return
    try:
        voiced_spans(p)
    except StoryError:
        _fail("voice the lines first — run acs story voice")
    runner = None
    try:
        if sound_plan.load_plan(p) is None:
            if env_flag("FAKE_BRAIN"):
                planner = FakeSoundPlanner()
            else:
                runner = _runner(p)
                planner = ClaudeSoundPlanner(runner)
            plan, notes = draft_plan(p, planner)
            sound_plan.write_plan_if_absent(p, plan)
            for note in notes:
                console.print(escape(note))
            console.print(f"drafted {escape(str(sound_plan.plan_path(p)))} — edit it if you like, then rerun")
            return
        plan = sound_plan.load_plan(p)
        if cue_ids is None and sound_plan.unplanned(plan, p.storyboard()):     # a reroll or --cue makes takes only
            if env_flag("FAKE_BRAIN"):
                planner = FakeSoundPlanner()
            else:
                runner = _runner(p)
                planner = ClaudeSoundPlanner(runner)
            _, notes = plan_new_beats(p, planner)
            for note in notes:
                console.print(escape(note))
            console.print(f"planned sound for the new beats in {escape(str(sound_plan.plan_path(p)))} — edit it "
                          "if you like, then rerun")
            return
        problems = sound_plan.plan_problems(plan, p.storyboard())
        if problems:
            _fail(sound_plan.problems_message(problems))
        backend, voice_backend = _make_sound_backend(p), make_voice_backend(p)
        problems = sound_problems(p, backend, voice_backend)
        if problems:
            _fail("\n".join(problems))
        outcomes = run_sound(p, backend, voice_backend, cue_ids=cue_ids, force_new=force_new,
                             attempts_max=attempts_max)
    except (BackendError, VoiceError) as e:
        _fail(getattr(e, "message", str(e)), code=2 if getattr(e, "fatal", True) else 1)
    except BrainError as e:
        _fail(e.message, code=1)
    except (StoryError, ProjectError) as e:
        _fail(str(e))
    finally:
        if runner is not None:
            p.log_usage("sound", runner.stats)
    cues = {c.id: c for c in plan.cues()}
    console.print(sound_table(outcomes, cues))
    for line in sound_candidate_lines(p, outcomes, cues):
        console.print(escape(line), soft_wrap=True)
    for line in sound_approve_hints(p, outcomes, cues):
        console.print(escape(line), soft_wrap=True)


@app.command("sound")
def sound(
    project: ProjectOpt = Path("."),
    cue: Annotated[Optional[list[str]], typer.Option("--cue", help="Only this cue (repeatable)")] = None,
) -> None:
    """Draft the sound plan (ambience and spot effects), then make sound candidates for each cue to listen to."""
    _sound_run(_load(project), list(cue) if cue else None)


@app.command("reroll")
def reroll(
    beat: str,
    project: ProjectOpt = Path("."),
    image: Annotated[bool, typer.Option("--image", help="Draw a new image take")] = False,
    line: Annotated[Optional[int], typer.Option("--line", min=1, help="Speak a new take of this line")] = None,
    music: Annotated[bool, typer.Option("--music", help="Make a new music candidate for this cue (c01, c02, ...)")] = False,
    sound: Annotated[bool, typer.Option("--sound", help="Make a new sound candidate for this cue (a01, e01, ...)")] = False,
) -> None:
    """Make one new take for a beat's image or line, or a new candidate for a music or sound cue."""
    is_sound_cue = re.match(r"^[ae]\d{2,}$", beat) is not None
    if sound or is_sound_cue:
        if not (sound and is_sound_cue) or image or line is not None or music:
            _fail("a sound cue (a01, e01, ...) is rerolled with: acs story reroll CUE --sound")
        _sound_run(_load(project), [beat], force_new=True, attempts_max=1)
        return
    is_cue = re.match(r"^c\d{2,}$", beat) is not None
    if music or is_cue:
        if not (music and is_cue) or image or line is not None:
            _fail("a music cue (c01, ...) is rerolled with: acs story reroll CUE --music")
        _music_run(_load(project), [beat], force_new=True, attempts_max=1)
        return
    if image == (line is not None):
        _fail("say what to reroll: --image or --line N")
    p = _load(project)
    if line is not None:
        backend = make_voice_backend(p)
        try:
            problems = voice_problems(p, backend)
        except VoiceError as e:
            _fail(e.message, code=2 if e.fatal else 1)
        except (StoryError, ProjectError) as e:
            _fail(str(e))
        if problems:
            _fail("\n".join(problems))
        try:
            lo = speak_line(p, backend, beat, line, force_new=True)
        except VoiceError as e:
            _fail(e.message, code=2 if e.fatal else 1)
        except (StoryError, ProjectError) as e:
            _fail(str(e))
        if lo.flag == "ok":
            console.print(f"[green]{escape(beat)} line {line}: picked {escape(lo.picked or '')}[/green]")
        else:
            console.print(f"[yellow]{escape(beat)} line {line}: the new take did not pass; kept "
                          f"{escape(lo.picked or 'no take')} — {escape(lo.note)}[/yellow]")
        return
    backend = make_image_backend(p)
    try:
        problems = image_problems(p, backend, p.story)
    except StoryError as e:
        _fail(str(e))
    if problems:
        _fail("\n".join(problems))
    checker, runner = _make_checker(p, True)
    try:
        out = draw_beat(p, backend, checker, beat, force_new=True)
    except BackendError as e:
        _fail(str(e), code=2 if str(e).startswith(UNREACHABLE) else 1)
    except StoryError as e:
        _fail(str(e))
    except BrainError as e:
        _fail(e.message, code=1)
    finally:
        if runner is not None:
            p.log_usage("reroll", runner.stats)
    if out.flag == "ok":
        console.print(f"[green]{escape(beat)}: picked {escape(out.picked or '')}[/green]")
    else:
        console.print(f"[yellow]{escape(beat)}: the new take did not pass; kept "
                      f"{escape(out.picked or 'no image')} — {escape(out.note)}[/yellow]")


@app.command("pick")
def pick(
    beat: str,
    take: str,
    project: ProjectOpt = Path("."),
    line: Annotated[Optional[int], typer.Option("--line", min=1, help="Which line (needed when a beat has several)")] = None,
) -> None:
    """Choose which take a beat uses."""
    p = _load(project)
    try:
        if take.startswith("t"):
            board = p.storyboard()
            b = next((b for b in board.beats if b.id == beat), None) if board else None
            if b is None:
                _fail(f"no beat '{beat}'")
            if line is None:
                if len(b.lines) > 1:
                    _fail(f"beat '{beat}' has {len(b.lines)} lines — say which with --line N")
                line = 1
            pick_line(p, beat, line, take)
        else:
            pick_image(p, beat, take)
    except StoryError as e:
        _fail(str(e))
    console.print(f"[green]{escape(beat)}: picked {escape(take)}[/green]")


def _render_and_report(p: StoryProject, preview: bool) -> None:
    try:
        stale = stale_picks(p)
    except StoryError as e:
        _fail(str(e))
    if stale:
        console.print(f"[yellow]warning: rendering with stale picks: {escape(', '.join(stale))} — their "
                      f"inputs changed since they were made; acs story images / acs story voice redoes them[/yellow]")
    try:
        with Progress("[progress.description]{task.description}", BarColumn(), TaskProgressColumn(),
                      TimeRemainingColumn(), console=console, transient=True) as bar:
            task = bar.add_task("rendering", total=None)
            result, sheet, report = render_all(
                p, preview=preview, progress=lambda done, total: bar.update(task, completed=done, total=total))
    except (StoryError, MediaError, OSError) as e:
        _fail(str(e))
    console.print(f"[green]{escape(str(result.video))}[/green]")
    if result.srt:
        console.print(f"[green]{escape(str(result.srt))}[/green]")
    console.print(f"[green]{escape(str(sheet))}[/green]")
    console.print(f"[green]{escape(str(report))}[/green]")
    console.print(f"{result.duration:.1f}s, {result.frames} frames, rendered in {result.seconds:.1f}s")
    if result.music_missing:
        console.print(f"[yellow]warning: no music (or stale) for {escape(', '.join(result.music_missing))} — "
                      f"run acs story music[/yellow]")
    if result.sound_missing:
        console.print(f"[yellow]warning: no sound (or stale) for {escape(', '.join(result.sound_missing))} — "
                      f"run acs story sound[/yellow]")
    if result.sound_note:
        console.print(f"[yellow]{escape(result.sound_note)}[/yellow]")


@app.command("render")
def render(
    project: ProjectOpt = Path("."),
    preview: Annotated[bool, typer.Option("--preview", help="Half-size, 15 fps; missing picks become placeholders")] = False,
) -> None:
    """Assemble the picked images and voice takes into export/story.mp4 (and captions.srt), plus the contact sheet and report."""
    _render_and_report(_load(project), preview)


@app.command("export")
def export(project: ProjectOpt = Path(".")) -> None:
    """Write export/resolve for DaVinci Resolve: silent clips per beat, music beds, captions.srt and an FCPXML timeline (voice lines are linked in place from the story folder)."""
    from .export.clips import SOUND_PLAN_ABSENT, SOUND_PLAN_BROKEN
    from .export.fcpxml import write_resolve_export
    p = _load(project)
    try:
        with Progress("[progress.description]{task.description}", BarColumn(), TaskProgressColumn(),
                      TimeRemainingColumn(), console=console, transient=True) as bar:
            task = bar.add_task("exporting clips", total=None)
            result = write_resolve_export(
                p, progress=lambda done, total: bar.update(task, completed=done, total=total))
    except (StoryError, MediaError, OSError) as e:
        _fail(str(e))
    for cid in result.music_missing:
        console.print(f"[yellow]no music for {escape(cid)} — left off the music lane[/yellow]")
    for cid in result.sound_missing:
        if cid == SOUND_PLAN_ABSENT:
            console.print("[yellow]no sound.yaml — run acs story sound[/yellow]")
        elif cid == SOUND_PLAN_BROKEN:
            console.print("[yellow]sound.yaml has problems — sound left off the export[/yellow]")
        else:
            console.print(f"[yellow]no sound for {escape(cid)} — left off the sound lanes[/yellow]")
    console.print(f"[green]{escape(str(result.folder))}[/green]")
    console.print("In Resolve: File → Import → Timeline… → export/resolve/timeline.fcpxml")


def _thumb_checker(p: StoryProject, runner: ClaudeRunner) -> ClaudeThumbChecker:
    return ClaudeThumbChecker(runner, p.story.images.review_px, publish_gpu.work_dir(p) / ".review")


@app.command("publish")
def publish(
    project: ProjectOpt = Path("."),
    redraft: Annotated[bool, typer.Option("--redraft", help="Draft publish.yaml again (the old one is kept as "
                                          "publish.prev.yaml)")] = False,
    redo: Annotated[Optional[int], typer.Option("--redo", help="Re-frame thumbnail N on the GPU")] = None,
    accept: Annotated[Optional[int], typer.Option("--accept", help="Accept thumbnail N as it is")] = None,
    cover: Annotated[bool, typer.Option("--cover", help="--redo/--accept act on cover N instead")] = False,
) -> None:
    """Make the YouTube kit in export/publish/: title, description with chapters and sources, tags and thumbnails."""
    if redo is not None and accept is not None:
        _fail("use --redo or --accept, not both")
    p = _load(project)
    runner = None
    shape = "cover" if cover else "thumbnail"
    try:
        if env_flag("FAKE_BRAIN"):
            publisher, checker = FakePublisher(), FakeThumbChecker()
        else:
            runner = _runner(p)
            publisher, checker = ClaudePublisher(runner), _thumb_checker(p, runner)
        if redraft or load_publish(p) is None:
            save_publish(p, draft_publish(p, publisher), keep_prev=redraft)
            console.print(f"drafted {escape(str(p.root / 'publish.yaml'))} — edit it if you like")
        result = build_kit(p, backend=make_image_backend(p), checker=checker,
                           redo=(redo, shape) if redo is not None else None,
                           accept=(accept, shape) if accept is not None else None)
    except BrainError as e:
        _fail(e.message, code=1)
    except BackendError as e:
        _fail(str(e), code=1)
    except StoryError as e:
        _fail(str(e))
    finally:
        if runner is not None:
            p.log_usage("publish", runner.stats)
    console.print(f"[bold]{escape(result.plan.title)}[/bold]")
    console.print(f"[green]{escape(str(result.folder))}[/green]")
    for note in result.notes:
        console.print(f"[yellow]{escape(note)}[/yellow]")
    for item in result.flagged:
        console.print(f"[yellow]needs you: {escape(item)}[/yellow]")
    if runner is not None:
        s = runner.stats
        console.print(f"brain: {s.calls} calls, {s.seconds:.0f}s, ${s.cost_usd:.2f}")


@app.command("status")
def status(project: ProjectOpt = Path(".")) -> None:
    """Show where the story stands and what to run next."""
    p = _load(project)
    try:
        st = story_status(p)
    except StoryError as e:
        _fail(str(e))
    console.print(f"[bold]{escape(p.story.title)}[/bold]")
    if st.reboard_pending:
        console.print("[yellow]an interrupted re-storyboard — run acs story board to finish it[/yellow]")
    elif st.script_changed:
        console.print("[yellow]script.md changed since the storyboard was made[/yellow]")
        console.print("  acs story board re-storyboards it (keeps unchanged pictures and lines).")
    for m in st.cast_missing:
        console.print(f"[yellow]cast: {escape(m)}[/yellow]")
    for label, picked, total, needs, stale in (
            ("lines", st.lines_picked, st.lines_total, st.lines_needs_you, st.lines_stale),
            ("images", st.images_picked, st.images_total, st.images_needs_you, st.images_stale)):
        console.print(f"{label}: {picked}/{total} picked")
        if needs:
            console.print(f"  flagged by the check: {escape(', '.join(needs))}")
        if stale:
            console.print(f"  stale: {escape(', '.join(stale))}")
    if st.music_enabled:
        console.print(f"music: {st.music_picked}/{st.music_total} picked")
        if st.music_needs_you:
            console.print(f"  flagged by the check: {escape(', '.join(st.music_needs_you))}")
        if st.music_stale:
            console.print(f"  stale: {escape(', '.join(st.music_stale))}")
    if st.sound_enabled:
        from filmkit import hf

        from .stages import stages
        sound = next(s for s in stages(p) if s.id == "sound")
        reason = hf.sound_ready(p.story.sound.runtime) if sound.skipped else None
        console.print(f"sound: skipped ({hf.skipped_why(reason)})" if reason
                      else "sound: no sound yet" if st.sound_no_plan
                      else f"sound: {st.sound_picked}/{st.sound_total} picked")
        if st.sound_needs_you:
            console.print(f"  flagged by the check: {escape(', '.join(st.sound_needs_you))}")
        if st.sound_stale:
            console.print(f"  stale: {escape(', '.join(st.sound_stale))}")
    for w in st.warnings:
        console.print(f"[yellow]{escape(w)}[/yellow]")
    flagged = st.lines_needs_you + st.images_needs_you + st.music_needs_you + st.sound_needs_you
    first, *more = _next_lines(p, flagged)
    print_hint(console, "next: " + first)
    for line in more:
        print_hint(console, "  and: " + line)


_APPROVE_WORDS = {"music": "acs story approve music CUE TAKE", "sound": "acs story approve sound CUE TAKE"}


def _cast_approvals(why: str) -> list[str]:
    """The approve commands for a waiting Cast stage, read from its detail ("approve: narrator voice, tom sheet"):
    voices first, then sheets; the id filled in when only one of that kind waits."""
    items = [x.strip() for x in why.split("approve:", 1)[-1].split(",") if x.strip()]
    out = []
    for kind, placeholder in (("voice", "AUDITION"), ("sheet", "TAKE")):
        ids = [x.rsplit(" ", 1)[0] for x in items if x.endswith(" " + kind)]
        if ids:
            out.append(f"acs story approve {kind} {ids[0] if len(ids) == 1 else 'ID'} {placeholder}")
    return out or ["acs story approve voice ID AUDITION", "acs story approve sheet ID TAKE"]


def _next_lines(p: StoryProject, flagged: list[str] | None = None) -> list[str]:
    """What to do next, from the same stage list the studio shows: one line, or one per thing waiting on you.
    `flagged`: picked takes that failed their check; they don't block anything, so they only get a mention."""
    from .stages import STORY_COMMANDS, next_step
    n = next_step(p)
    if n.stage is None:
        look = f"; look over the flagged picks first: {', '.join(sorted(flagged))}" if flagged else ""
        return ["nothing — everything is done" + look]
    if n.command:
        return [hint(n.command, p.root)]
    if n.needs_you and n.stage == "cast":
        return [hint(c, p.root) for c in _cast_approvals(n.why)]
    if n.needs_you and n.stage in _APPROVE_WORDS:
        return [hint(_APPROVE_WORDS[n.stage], p.root)]
    fallback = f"acs story {n.stage}"
    return [hint(fallback, p.root) if fallback in STORY_COMMANDS else n.why]


@app.command("make")
def make(
    project: ProjectOpt = Path("."),
    preview: Annotated[bool, typer.Option("--preview", help="Half-size, 15 fps; missing picks become placeholders")] = False,
) -> None:
    """Speak every line, draw every image, then render — stopping at the first stage that cannot run."""
    p = _load(project)
    console.print("[bold]voice[/bold]")
    voice(project=p.root, beat=None)
    console.print("[bold]images[/bold]")
    images(project=p.root, beat=None, no_check=False)
    console.print("[bold]render[/bold]")
    _render_and_report(p, preview)


class _AutoCommand(TyperCommand):
    """`auto` still takes the story folder as a bare argument, but its usage line shows only -p."""

    def collect_usage_pieces(self, ctx):
        return [x for x in super().collect_usage_pieces(ctx) if x.lower() != "[directory]"]


@app.command("auto", cls=_AutoCommand)
def auto(
    directory: Annotated[Optional[Path], typer.Argument(hidden=True, help="The story folder (use -p)")] = None,
    project: ProjectOpt = Path("."),
    preview: Annotated[bool, typer.Option("--preview", help="Half-size, 15 fps render")] = False,
) -> None:
    """Carry the story from wherever it is to a finished video, making the choices itself and recording them in export/decisions.md."""
    p = _load(directory if directory is not None else project)
    if env_flag("FAKE_BRAIN"):
        checker, _ = _make_checker(p, True)
        brains = Brains(writer=FakeWriter(), boarder=FakeBoarder(), picker=FakeSheetPicker(),
                        drafter=FakeVoiceDrafter(), checker=checker, music_planner=FakeMusicPlanner(),
                        sound_planner=FakeSoundPlanner(), publisher=FakePublisher(),
                        thumb_checker=FakeThumbChecker())
    else:
        runner = _runner(p)
        checker = (ClaudeImageChecker(runner, p.story.images.review_px) if p.story.images.check else None)
        brains = Brains(writer=ClaudeWriter(runner), boarder=ClaudeBoarder(runner),
                        picker=ClaudeSheetPicker(runner, p.story.images.review_px),
                        drafter=ClaudeVoiceDrafter(runner), checker=checker, runner=runner,
                        music_planner=ClaudeMusicPlanner(runner), sound_planner=ClaudeSoundPlanner(runner),
                        publisher=ClaudePublisher(runner), thumb_checker=_thumb_checker(p, runner))
    try:
        result = run_auto(p, brains=brains, image_backend=make_image_backend(p),
                          voice_backend=make_voice_backend(p),
                          music_backend=_make_music_backend(p) if p.story.music.enabled else None,
                          sound_backend=_make_sound_backend(p) if p.story.sound.enabled else None, preview=preview,
                          progress=lambda stage: console.print(f"[bold]{escape(stage)}[/bold]"))
    except ScriptProblem as e:
        _fail("\n".join(f"line {n}: {msg}" for n, msg in e.problems))
    except BoardProblem as e:
        _fail("the brain's storyboard broke these rules:\n" + "\n".join(f"- {m}" for m in e.problems), code=1)
    except BackendError as e:
        _fail(str(e), code=2 if str(e).startswith(UNREACHABLE) else 1)
    except VoiceError as e:
        _fail(e.message, code=2 if e.fatal else 1)
    except BrainError as e:
        _fail(e.message, code=1)
    except (StoryError, ProjectError, MediaError, OSError) as e:
        _fail(str(e))
    console.print(f"[green]{escape(str(result.video))}[/green]")
    console.print(f"[green]{escape(str(result.decisions))}[/green]")
    if brains.runner is not None:
        s = brains.runner.stats
        console.print(f"brain: {s.calls} calls, {s.seconds:.0f}s, ${s.cost_usd:.2f}")
    if result.needs_you:
        console.print("[yellow]needs you:[/yellow]")
        for item in result.needs_you:
            console.print(f"  {escape(item)}")
    else:
        console.print("nothing needs you")


@app.command("doctor")
def doctor(project: Annotated[Optional[Path], typer.Option("--project", "-p", help="Story project folder")] = None) -> None:
    """Check that the tools, services and model files stories need are here."""
    from filmkit.doctor import machine_target, print_results, run_checks
    from filmkit.settings import existing_root, load_settings
    from .doctor import story_target
    target = (machine_target(existing_root(Path.cwd(), load_settings()[0])) if project is None
              else story_target(_load(project)))
    raise typer.Exit(print_results(run_checks(target), console))
