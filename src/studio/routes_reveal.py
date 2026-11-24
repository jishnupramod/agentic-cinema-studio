"""POST /api/{films|stories}/{name}/reveal: show a file (or open a folder) of a project in Finder, from inside it only."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict

from .projects import NotFound, ProjectRef, find

KINDS = {"films": "film", "stories": "story"}
router = APIRouter()


class RevealBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str = ""          # relative to the project folder; "" is the project folder itself


def _open(argv: list[str]) -> None:
    subprocess.run(argv, check=False, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                   timeout=10)


def resolve_inside(ref: ProjectRef, rel: str) -> Path:
    """An existing file or folder inside the project; a path that leaves it (.., absolute, a link out) is NotFound."""
    if "\x00" in rel or rel.startswith(("/", "~")):
        raise NotFound()
    try:
        root = ref.path.resolve()
        path = (root / rel).resolve()
        if (path != root and root not in path.parents) or not path.exists():
            raise NotFound()
    except (OSError, RuntimeError, ValueError):     # a link loop, a name too long
        raise NotFound() from None
    return path


def open_argv(path: Path) -> list[str]:
    """Open a plain folder; reveal anything else. An app or document package (Evil.app, a .key) is a folder too,
    and `open` would launch it, so only a folder without a suffix is opened."""
    return ["open", str(path)] if path.is_dir() and not path.suffix else ["open", "-R", str(path)]


@router.post("/api/{kinds}/{name}/reveal")
def reveal(kinds: str, name: str, body: RevealBody, request: Request):
    if kinds not in KINDS:
        raise NotFound()
    path = resolve_inside(find(request.app.state.root, KINDS[kinds], name), body.path)
    if sys.platform != "darwin":
        return JSONResponse({"error": "Show in Finder works on macOS only; the file is at " + str(path)},
                            status_code=501)
    try:
        _open(open_argv(path))
    except (OSError, subprocess.SubprocessError):
        return JSONResponse({"error": f"Finder didn't open; the file is at {path}"}, status_code=500)
    return {"path": str(path)}
