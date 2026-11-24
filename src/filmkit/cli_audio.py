"""CLI surface for character voices and the dialogue loop: `acs film voices ...` and
`acs film dialogue`. This module only parses arguments and prints -- everything it does
happens in `filmkit.audio.*` (never an LLM) or `filmkit.brain.voices` (the one brain call
`voices draft` makes). Deliberately independent of `cli.py` (shared helpers live in
`cli_common.py` instead) so this module can be imported on its own; `cli.py` calls
`register(app)` to add its commands onto the main app.
"""

from __future__ import annotations

from filmkit.env import env_flag
from filmkit.hints import print_hint

from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated, Optional

import typer
from rich.table import Table

from .audio import engines
from .audio.backend import VoiceBackend, VoiceError
from .audio.check import WORDS_REASON_PREFIX
from .audio.direct import direct_dialogue
from .audio.report import write_dialogue_report
from .audio.voices import (
    approve_audition,
    audition,
    draft_voices,
    lines_by_speaker,
    load_voice,
    reference_path,
    revoice_at,
    transcribe_reference,
    voice_dir,
    voice_ready,
)
from .brain import BrainError
from .brain.runner import ClaudeRunner
from .brain.voices import ClaudeVoiceDrafter, FakeVoiceDrafter
from .edit import edit_voice_engine
from .editcore import EditBroken
from .cli_common import ProjectOpt, SeedOpt, _brain_usage_line, _fail, _load, console
from .models import Film
from .project import Project, ProjectError
from .stages import voice_groups

voices_app = typer.Typer(no_args_is_help=True, add_completion=False,
                          help="Draft, audition and approve character voices for dialogue.")

CharactersArg = Annotated[Optional[list[str]], typer.Argument(
    help="Character ids (default: every character with a dialogue line)")]
PendingOpt = Annotated[bool, typer.Option(
    "--pending", help="Only the speakers `acs film status` says need this step (not with character ids)")]
DialogueShotsArg = Annotated[Optional[list[str]], typer.Argument(
    help="Shot ids (default: every shot with a line and no approved dialogue)")]


def register(app: typer.Typer) -> None:
    """Add the `voices` sub-app and the `dialogue` command onto `app`. Called once from
    `cli.py`; kept as a function (rather than acting on import) so importing this module
    never has a side effect on someone else's `typer.Typer`."""
    app.add_typer(voices_app, name="voices")
    app.command(name="dialogue")(dialogue)


def make_voice_backend(film: Film) -> VoiceBackend:
    """The shared factory: fake under `ACS_FAKE_VOICE=1`, else Qwen3 or VoiceStudio by engine."""
    return engines.make_voice_backend(film.audio)


def _check_known_characters(p: Project, characters: list[str]) -> None:
    """Refuse before any work if any of `characters` isn't in the project's bible.
    Without this, a typo'd id (e.g. `voices audition herro`) would create
    `bible/characters/herro/voice/...` for a character that doesn't exist, after which
    every `Project.load` fails on the incomplete folder -- see `_require_character` in
    `audio/voices.py` for the same check done again, deeper down, as defence in depth."""
    unknown = [cid for cid in characters if cid not in p.characters]
    if unknown:
        known = ", ".join(sorted(p.characters)) or "(none)"
        _fail(f"unknown character '{unknown[0]}' — known: {known}")


# --- voices draft ------------------------------------------------------------------

@voices_app.command("draft")
def voices_draft(characters: CharactersArg = None, project: ProjectOpt = Path("."), pending: PendingOpt = False):
    """Ask the brain to draft a plain-words voice description for each character with
    dialogue, from the bible entry and their lines. Writes voice.yaml only where none
    exists yet -- your edits, and an already-approved voice, are never overwritten.
    --pending drafts only the speakers with no voice.yaml yet."""
    p = _load(project)
    speaker_lines = lines_by_speaker(p)

    if characters and pending:
        _fail("name characters or use --pending, not both")
    if pending:
        todo = voice_groups(p).no_voice
        if not todo:
            console.print("every speaker already has a voice")
            return
        speaker_lines = {cid: lines for cid, lines in speaker_lines.items() if cid in todo}
    elif characters:
        _check_known_characters(p, characters)
        filtered = {cid: lines for cid, lines in speaker_lines.items() if cid in characters}
        if not filtered:
            has_lines = ", ".join(sorted(speaker_lines)) or "(none)"
            _fail(f"no dialogue line for {', '.join(characters)} — characters with lines: {has_lines}")
        speaker_lines = filtered

    if env_flag("FAKE_BRAIN"):
        drafter, runner = FakeVoiceDrafter(), None
    else:
        root = p.root
        runner = ClaudeRunner(model=p.film.brain.model, timeout_s=p.film.brain.call_timeout_s,
                              log_dir=root / "brain/voices/log", add_dirs=[root],
                              effort=p.film.brain.effort)
        drafter = ClaudeVoiceDrafter(runner)

    try:
        drafts = drafter.draft(p.characters, speaker_lines)
    except BrainError as e:
        _fail(e.message, code=1)

    if not drafts:
        console.print("no characters with dialogue to draft a voice for")
        return

    written = set(draft_voices(p, drafts))
    for cid in drafts:
        if cid in written:
            console.print(f"wrote voice.yaml for {cid}")
        else:
            console.print(f"kept your voice.yaml for {cid}")
    console.print(_brain_usage_line(runner))


# --- voices audition ------------------------------------------------------------------

_NEUTRAL_LINE = "This is how I sound when I speak."


@voices_app.command("audition")
def voices_audition(
    characters: CharactersArg = None,
    project: ProjectOpt = Path("."),
    candidates: Annotated[Optional[int], typer.Option(
        "--candidates", help="How many fresh candidates to render (default: audio.candidates)")] = None,
    line: Annotated[Optional[str], typer.Option(
        "--line", help="Test line to speak (default: the character's first line, "
                        "else a neutral sentence)")] = None,
    seed: SeedOpt = None,
    pending: PendingOpt = False,
):
    """Render fresh candidate takes of a design voice saying a test line, for you to
    listen to before approving one as the character's reference (`voices approve`).
    --pending auditions only the design voices that are not ready and have no auditions yet."""
    p = _load(project)
    if characters and pending:
        _fail("name characters or use --pending, not both")
    if characters:
        _check_known_characters(p, characters)
    speaker_lines = lines_by_speaker(p)
    if pending:
        cids = voice_groups(p).no_auditions
        if not cids:
            console.print("no voice is waiting for auditions")
            return
    else:
        cids = characters or sorted(speaker_lines)
    if not cids:
        _fail("no characters to audition -- name one, or give a character a dialogue line first")

    backend = make_voice_backend(p.film)
    count = candidates if candidates is not None else p.film.audio.candidates

    for cid in cids:
        cid_line = line or (speaker_lines.get(cid) or [None])[0] or _NEUTRAL_LINE
        try:
            records, unmatched = audition(p.root, cid, backend, p.film, count=count,
                                          line=cid_line, seed=seed)
        except ValueError as e:
            console.print(f"[yellow]skipped[/yellow] {cid}: {e}")
            continue
        except ProjectError as e:
            _fail(str(e))
        except VoiceError as e:
            _fail(e.message, code=2 if e.fatal else 1)

        spec = load_voice(p.root, cid)
        instruct = (spec.instruct if spec else "") or "(none)"
        console.print(f"{cid} voice design: {instruct}")
        console.print(f"{cid}: {voice_dir(p.root, cid) / 'auditions'}")
        failed = 0
        for record in records:
            duration = f"{record.duration:.2f}s" if record.duration is not None else "?"
            if record.verdict == "pass":
                status = "pass"
            elif record.verdict == "fail":
                status = f"FAIL: {'; '.join(record.reasons)}"
                # the buzz hint below is for buzz: a candidate that only drops or adds words is speech
                failed += not all(r.startswith(WORDS_REASON_PREFIX) for r in record.reasons)
            else:
                status = "; ".join(record.reasons) or "not checked"
            console.print(f"{record.file} ({duration}) {status}")
        if unmatched:
            console.print(f"{cid}: not used from your description: {', '.join(unmatched)}")
        if records and failed > len(records) / 2:
            console.print("[yellow]most candidates failed — try removing the pitch or the "
                          "accent from instruct in voice.yaml[/yellow]")


# --- voices approve ------------------------------------------------------------------

@voices_app.command("approve")
def voices_approve(
    character: str,
    audition_id: str,
    project: ProjectOpt = Path("."),
    replace_reference: Annotated[bool, typer.Option(
        "--replace-reference",
        help="Replace reference.wav even when it isn't a previously approved audition "
             "(e.g. your own recording)")] = False,
    force: Annotated[bool, typer.Option(
        "--force", help="Approve even though the audition failed its check "
                         "(usually buzz, not speech) -- listen to it first")] = False,
):
    """Copy an audition to the character's reference.wav and record it as approved. A
    reference.wav that isn't a previously approved audition (your own recording) is only
    replaced with --replace-reference. An audition that failed its check (usually buzz, not
    speech) is only approved with --force."""
    p = _load(project)
    _check_known_characters(p, [character])
    had_reference = reference_path(p.root, character).exists()
    try:
        approve_audition(p.root, character, audition_id,
                         replace_reference=replace_reference, force=force)
    except (ValueError, ProjectError) as e:
        _fail(str(e))
    console.print(f"[green]{character}: approved {audition_id} as the reference voice[/green]")
    if had_reference:
        console.print("[yellow]dialogue takes made with the previous voice no longer count[/yellow]")


# --- voices transcribe ------------------------------------------------------------------

@voices_app.command("transcribe")
def voices_transcribe(character: str, project: ProjectOpt = Path(".")):
    """Fill in a cloned voice's ref_text by transcribing its reference.wav. A drafted voice
    that was never approved switches to the recording (source: clone)."""
    p = _load(project)
    _check_known_characters(p, [character])
    backend = make_voice_backend(p.film)
    try:
        before = load_voice(p.root, character)
        spec = transcribe_reference(p.root, character, backend, p.film)
    except (ValueError, ProjectError) as e:
        _fail(str(e))
    except VoiceError as e:
        _fail(e.message, code=2 if e.fatal else 1)
    if before is not None and before.source != spec.source:
        console.print(f"{character}: now uses your recording (source: clone) — "
                      f"set source: design in voice.yaml to go back to designed voices")
    console.print(f'{character}: ref_text = "{spec.ref_text}"')


# --- voices revoice ------------------------------------------------------------------

@voices_app.command("revoice")
def voices_revoice(
    project: ProjectOpt = Path("."),
    engine: Annotated[str, typer.Option(
        "--engine", help="Voice engine: qwen3 or voicestudio:<engine>")] = "qwen3",
):
    """Switch the film to another voice engine. Designed voices are set aside (kept in
    voice.prev-*) to be designed again; recorded voices are kept. Dialogue takes made with the
    old engine then count as stale."""
    p = _load(project)
    chars = p.root / "bible/characters"
    cids = [d.name for d in sorted(chars.iterdir())] if chars.is_dir() else []
    try:
        engines.parse_engine(engine)
        for cid in cids:   # every voice.yaml must read before anything moves or the engine changes
            load_voice(p.root, cid)
        edit_voice_engine(p, engine.strip())
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        ids = [cid for cid in cids if revoice_at(voice_dir(p.root, cid), stamp)]
    except (ValueError, ProjectError, EditBroken) as e:
        _fail(str(e), code=1)
    print_hint(console, f"re-voicing with {engine}: set aside {', '.join(ids) or 'nothing'} — next: "
                  f"acs film voices audition --pending, approve the voices, then acs film dialogue")


# --- voices list ------------------------------------------------------------------

@voices_app.command("list")
def voices_list(project: ProjectOpt = Path(".")):
    """Show every character's voice: source, description/instruct, approved audition,
    whether a reference recording exists, how many lines they have, and whether the voice
    is ready for `acs film dialogue` (or why not)."""
    p = _load(project)
    speaker_lines = lines_by_speaker(p)
    table = Table()
    for col in ("character", "source", "description / instruct", "approved", "reference", "lines", "ready"):
        table.add_column(col)
    for cid in p.characters:
        try:
            spec = load_voice(p.root, cid)
            problem = voice_ready(p.root, cid)
        except ProjectError as e:
            _fail(str(e))
        source = spec.source if spec else "-"
        text = (spec.instruct or spec.description) if spec else ""
        approved = spec.approved if spec and spec.approved else "-"
        has_reference = "yes" if reference_path(p.root, cid).exists() else "no"
        table.add_row(cid, source, text or "-", approved, has_reference,
                      str(len(speaker_lines.get(cid, []))), problem or "yes")
    console.print(table)


# --- dialogue ------------------------------------------------------------------

def _dialogue_table(outcomes) -> Table:
    table = Table()
    for col in ("shot", "speaker", "recommended", "flag", "reason"):
        table.add_column(col)
    for o in outcomes:
        table.add_row(o.shot_id, o.speaker or "-", o.recommended or "-", o.flag, o.reason)
    return table


def dialogue(shots: DialogueShotsArg = None, project: ProjectOpt = Path("."), seed: SeedOpt = None):
    """Speak each shot's dialogue line.

    Checks and retakes within budget. Never approves anything: listen to the recommended take, then run
    `acs film approve`."""
    p = _load(project)
    known = [s.id for s in p.shots]
    unknown = [sid for sid in shots or [] if sid not in known]
    if unknown:                    # every id first: an unknown one speaks nothing
        _fail(f"unknown shot '{unknown[0]}' — known: {', '.join(known) or '(none)'}")
    backend = make_voice_backend(p.film)
    try:
        result = direct_dialogue(p, backend, shot_ids=shots or None, seed=seed, log=console.print)
    except VoiceError as e:
        _fail(e.message, code=2)
    except ProjectError as e:
        _fail(str(e))
    console.print(_dialogue_table(result.outcomes))
    report_path = write_dialogue_report(p, result=result)
    console.print(f"report: {report_path}")
    if result.stopped or result.takes_failed:
        raise typer.Exit(1)
