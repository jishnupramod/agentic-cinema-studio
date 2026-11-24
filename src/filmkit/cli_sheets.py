"""`acs film sheets draw | approve | status`: reference sheets for characters and locations. Parsing and printing
only -- the behaviour lives in `filmkit.sheets`."""

from __future__ import annotations

from filmkit.env import env_flag

import re
from pathlib import Path
from typing import Annotated, Optional

import typer
from rich.table import Table

from .brain.runner import ClaudeRunner
from .brain.sheet_pick import ClaudeSheetPicker, FakeSheetPicker, SheetPicker
from .cli_common import ProjectOpt, SeedOpt, _brain_usage_line, _fail, _load, console
from .export.sheets import write_sheets_contact, write_sheets_report
from .project import Project, ProjectError
from .sheets import (Approval, PreflightError, SheetError, Subject, approve_recommended, approve_sheet,
                     draw_sheets, status_rows, used_subjects)

sheets_app = typer.Typer(no_args_is_help=True, add_completion=False,
                         help="Draw, check and approve reference sheets for characters and locations.")

IdsArg = Annotated[Optional[list[str]], typer.Argument(
    help="Character or location ids (character:ID / location:ID when both share one). "
         "Default: every one in use that has no reference image")]
ApproveArg = Annotated[Optional[list[str]], typer.Argument(
    help="ID TAKE, or with --recommended, ids (default: every id with a recommendation)")]

_SHEET_ID_RE = re.compile(r"s\d{3,}")


def register(app: typer.Typer) -> None:
    app.add_typer(sheets_app, name="sheets")


def make_picker(project: Project) -> tuple[SheetPicker, ClaudeRunner | None]:
    if env_flag("FAKE_BRAIN"):
        return FakeSheetPicker(), None
    film = project.film
    runner = ClaudeRunner(model=film.brain.model, timeout_s=film.brain.call_timeout_s,
                          log_dir=project.root / "brain/log", add_dirs=[project.root], effort=film.brain.effort)
    return ClaudeSheetPicker(runner, film.brain.image_px), runner


@sheets_app.command("draw")
def draw(ids: IdsArg = None, project: ProjectOpt = Path("."), seed: SeedOpt = None):
    """Draw candidates, let the brain recommend one per character or location. Never approves."""
    from .cli import make_backend   # here, not at import time: cli.py imports this module

    p = _load(project)
    try:
        picker, brain_runner = make_picker(p)
        result = draw_sheets(p, make_backend(p), picker, ids or None, seed=seed, log=console.print)
    except (SheetError, PreflightError, ProjectError) as e:
        _fail(str(e))
    except OSError as e:
        _fail(f"could not write sheets: {e}")
    if not result.outcomes:
        if result.skipped:
            _print_skipped(result.skipped)
        elif not used_subjects(p):
            console.print("no shot uses a character or location yet — run acs film breakdown, or name ids to draw")
        else:
            console.print("every character and location in use has a reference image")
        return
    table = Table()
    for col in ("subject", "drawn", "status", "recommended", "reason"):
        table.add_column(col)
    for o in result.outcomes:
        table.add_row(o.subject.label, str(len(o.drawn)), o.status, o.take_id or "-", o.reason)
    console.print(table)
    for o in result.outcomes:
        if o.rewrite:
            console.print(f"[yellow]suggested description[/yellow] {o.subject.label}: {o.rewrite}")
    _print_skipped(result.skipped)
    usage = _brain_usage_line(brain_runner)
    try:
        console.print(f"contact sheet: {write_sheets_contact(p, result.outcomes)}")
        console.print(f"report: {write_sheets_report(p, result.outcomes, usage)}")
    except OSError as e:
        _fail(f"could not write the contact sheet or report: {e}")
    console.print(usage)
    if not result.ok:
        raise typer.Exit(1)


def _print_skipped(skipped: list[tuple[Subject, str]]) -> None:
    for subject, why in skipped:
        console.print(f"[yellow]skipped[/yellow] {subject.label}: {why}")


def _print_approval(p: Project, a: Approval) -> None:
    console.print(f"[green]{a.subject.label}: approved {a.take_id} → {a.path.relative_to(p.root)}[/green]")
    for line in a.stale:
        console.print(f"[yellow]warning[/yellow] {line}")


@sheets_app.command("approve")
def approve(
    args: ApproveArg = None,
    project: ProjectOpt = Path("."),
    recommended: Annotated[bool, typer.Option(
        "--recommended", help="Approve each recommended sheet; positionals are then ids, not ID TAKE")] = False,
):
    """Copy a sheet candidate into refs/ as 00_sheet.png: `approve ID TAKE` or `approve --recommended [IDS…]`."""
    p = _load(project)
    try:
        if recommended:
            if any(_SHEET_ID_RE.fullmatch(a) for a in args or []):
                _fail("--recommended takes ids, not a take id; drop --recommended to approve one take")
            result = approve_recommended(p, args or None)
            for a in result.approved:
                _print_approval(p, a)
            _print_skipped(result.skipped)
            if not result.approved and not result.skipped:
                console.print("nothing to approve — run acs film sheets draw first")
            return
        if not args or len(args) != 2:
            _fail("usage: sheets approve ID TAKE  (or: sheets approve --recommended [IDS...])")
        _print_approval(p, approve_sheet(p, args[0], args[1]))
    except (SheetError, ProjectError) as e:
        _fail(str(e))
    except OSError as e:
        _fail(f"could not write the approved sheet: {e}")


@sheets_app.command("status")
def status(project: ProjectOpt = Path(".")):
    """Every character and location: shots using it, refs, candidates, recommendation, approval."""
    p = _load(project)
    table = Table()
    for col in ("subject", "used by", "refs", "candidates", "recommended", "approved"):
        table.add_column(col)
    for r in status_rows(p):
        table.add_row(r.subject.label, str(r.used_by), str(r.refs), str(r.candidates), r.recommended, r.approved)
    console.print(table)
