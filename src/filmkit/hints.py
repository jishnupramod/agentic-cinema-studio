"""Printable, pasteable command hints: `acs story write -p stories/moon`, never wrapped mid-path."""
from __future__ import annotations

import shlex
from pathlib import Path


def hint(command: str, project: Path | None = None, *, cwd: Path | None = None) -> str:
    """`command` plus `-p <project>`: the path is relative to `cwd` (default: the current folder) when the project is
    inside it, else absolute; quoted when it needs it."""
    if project is None:
        return command
    base = (cwd or Path.cwd()).resolve()
    p = Path(project).expanduser().resolve()
    try:
        shown = p.relative_to(base)
        arg = str(shown) if str(shown) != "." else "."
    except ValueError:
        arg = str(p)
    return f"{command} -p {shlex.quote(arg)}"


def print_hint(console, text: str) -> None:
    """Print a hint on one logical line (the terminal soft-wraps it), no markup or highlighting."""
    console.print(text, soft_wrap=True, highlight=False, markup=False)
