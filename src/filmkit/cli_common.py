"""A handful of CLI helpers shared by `cli.py` and `cli_audio.py`, kept in their own module
so neither of those two ever has to import from the other. Like `cli.py`/`cli_audio.py`,
this module only parses/formats and prints -- no behavior lives here.
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, NoReturn, Optional

import typer
from rich.console import Console

from .brain.fake import FakeBrain
from .brain.runner import ClaudeRunner
from .project import Project, ProjectError

console = Console()

ProjectOpt = Annotated[Path, typer.Option("--project", "-p", help="Film project folder")]
SeedOpt = Annotated[Optional[int], typer.Option("--seed", help="Base seed; each retake's seed increments from it")]


def _fail(message: str, code: int = 2) -> NoReturn:
    console.print(f"[red]{message}[/red]")
    raise typer.Exit(code)


def _load(path: Path) -> Project:
    if not (Path(path) / "film.yaml").is_file():
        _fail("No film here. Run it inside a film folder or pass -p FOLDER.")
    try:
        return Project.load(path)
    except ProjectError as e:
        _fail(str(e))


def _usage_line(stats) -> str:
    return (f"brain: {stats.calls} call(s), {stats.turns} turn(s), {stats.seconds:.1f}s, "
            f"{stats.input_tokens} in / {stats.output_tokens} out tokens, ${stats.cost_usd:.2f}")


def _brain_usage_line(brain) -> str:
    """The usage line for a review/direct `brain` (a `FakeBrain`/`ClaudeBrain`, read via
    its `.runner`), or -- for a breakdown, which has no single "brain" object, or a voice
    drafter -- a `ClaudeRunner` directly, or `None` for a fake stand-in."""
    if brain is None or isinstance(brain, FakeBrain):
        return "brain: fake"
    stats = brain.stats if isinstance(brain, ClaudeRunner) else brain.runner.stats
    return _usage_line(stats)
