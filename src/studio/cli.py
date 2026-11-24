"""`studio`: start the local review desk for the films/ and stories/ under --root and open it in the browser."""
from __future__ import annotations

import fcntl
import secrets
import socket
import webbrowser
from pathlib import Path
from typing import Annotated

import typer

from .app import STATIC_DIR, create_app

app = typer.Typer(add_completion=False, help="Review and approve your films and stories in the browser.")


def _free_port(start: int) -> int:
    for port in range(start, start + 50):
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    typer.echo(f"no free port from {start} to {start + 49}")
    raise typer.Exit(2)


def _lock_root(root: Path):
    """Hold an exclusive lock on the root for this process's life: two studios on one root would share one job queue."""
    (root / ".studio").mkdir(exist_ok=True)
    f = open(root / ".studio" / "studio.lock", "w")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        typer.echo(f"another studio is already running for {root}")
        raise typer.Exit(2)
    return f


def make_server(studio_app, port: int):
    """A uvicorn server that ends open event streams the moment it is asked to exit; otherwise uvicorn waits for
    them to close before running lifespan shutdown (which stops the job runner)."""
    import uvicorn

    class StudioServer(uvicorn.Server):
        def handle_exit(self, sig, frame):
            studio_app.state.hub.close()
            super().handle_exit(sig, frame)

    return StudioServer(uvicorn.Config(studio_app, host="127.0.0.1", port=port, log_level="warning",
                                       timeout_graceful_shutdown=3))


def serve(studio_app, port: int) -> None:
    make_server(studio_app, port).run()


def start_studio(root: Path | None, port: int, no_open: bool) -> None:
    if not (STATIC_DIR / "index.html").is_file():
        typer.echo("the studio's web UI is missing from this install — reinstall Agentic Cinema Studio "
                   "(in a source checkout, build it with npm --prefix web run build)", err=False)
        raise typer.Exit(2)
    from .jobs import JobRunner
    from filmkit.settings import load_settings, resolve_root
    root = resolve_root(root, Path.cwd(), load_settings()[0]).resolve()
    lock = _lock_root(root)
    key = secrets.token_hex(32)
    port = _free_port(port)
    runner = JobRunner(root)
    url = f"http://127.0.0.1:{port}/?key={key}"
    typer.echo(f"studio: {url}")
    if not no_open:
        webbrowser.open(url)
    serve(create_app(root, key, port=port, runner=runner), port)
    lock.close()


@app.command()
def main(root: Annotated[Path, typer.Option("--root", help="Folder holding films/ and stories/")] = Path("."),
         port: Annotated[int, typer.Option("--port")] = 8787,
         no_open: Annotated[bool, typer.Option("--no-open", help="Don't open the browser")] = False):
    """Open Agentic Cinema Studio in your browser."""
    start_studio(root, port, no_open)
