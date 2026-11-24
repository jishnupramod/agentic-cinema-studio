"""GET /api/projects: every film and story under the root, summarised. POST /api/projects: make a new one."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from .create import create_project
from .projects import discover, summarize

router = APIRouter()


@router.get("/api/projects")
def list_projects(request: Request):
    return [summarize(ref).to_dict() for ref in discover(request.app.state.root)]


@router.post("/api/projects", status_code=201)
async def create(request: Request, body: Any = Body(None)):
    made = await run_in_threadpool(create_project, request.app.state.root, body)
    watcher = getattr(request.app.state, "watcher", None)
    if watcher is not None:
        await watcher.ensure_watching()
    hub = getattr(request.app.state, "hub", None)
    if hub is not None:
        hub.publish("project_changed", dict(made))
    return JSONResponse(made, status_code=201)
