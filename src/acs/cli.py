"""`acs`: one command for Agentic Cinema Studio. No subcommand opens the studio; `story` and `film` mount the
storykit and filmkit apps; `setup` and `doctor` sit at the top level."""
from __future__ import annotations

from pathlib import Path
from typing import Annotated, Optional

import typer

from filmkit import cli as film_cli
from filmkit import cli_setup
from storykit import cli as story_cli

app = typer.Typer(
    add_completion=False,
    help="Agentic Cinema Studio makes narrated story videos and animated films on your Mac, with Claude Code as the "
         "director. Run `acs` to open the studio.")


@app.callback(invoke_without_command=True)
def studio(ctx: typer.Context,
           root: Annotated[Optional[Path], typer.Option("--root", help="Folder holding films/ and stories/")] = None,
           port: Annotated[int, typer.Option("--port")] = 8787,
           no_open: Annotated[bool, typer.Option("--no-open", help="Don't open the browser")] = False):
    if ctx.invoked_subcommand is None:
        from studio import cli as studio_cli
        studio_cli.start_studio(root, port, no_open)


app.add_typer(story_cli.app, name="story")
app.add_typer(film_cli.app, name="film")
cli_setup.register(app)
