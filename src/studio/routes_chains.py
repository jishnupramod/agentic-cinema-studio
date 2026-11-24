"""POST/GET/DELETE /api/films/{name}/chain and /api/stories/{name}/chain: start, read and stop a project's chain."""
from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from .chains import Chain, ChainConflict
from .projects import find

router = APIRouter()


def _start(request: Request, kind: str, name: str):
    find(request.app.state.root, kind, name)
    try:
        chain = request.app.state.chains.start(kind, name)
    except ChainConflict as e:
        return JSONResponse({"error": str(e), "can_force": False}, status_code=409)
    return JSONResponse(chain.model_dump(), status_code=201)


def _get(request: Request, kind: str, name: str) -> Chain | None:
    find(request.app.state.root, kind, name)
    return request.app.state.chains.get(kind, name)


def _stop(request: Request, kind: str, name: str) -> Chain:
    find(request.app.state.root, kind, name)
    return request.app.state.chains.stop(kind, name)


@router.post("/api/films/{name}/chain", status_code=201)
def start_film(name: str, request: Request):
    return _start(request, "film", name)


@router.post("/api/stories/{name}/chain", status_code=201)
def start_story(name: str, request: Request):
    return _start(request, "story", name)


@router.get("/api/films/{name}/chain")
def get_film(name: str, request: Request) -> Chain | None:
    return _get(request, "film", name)


@router.get("/api/stories/{name}/chain")
def get_story(name: str, request: Request) -> Chain | None:
    return _get(request, "story", name)


@router.delete("/api/films/{name}/chain")
def stop_film(name: str, request: Request) -> Chain:
    return _stop(request, "film", name)


@router.delete("/api/stories/{name}/chain")
def stop_story(name: str, request: Request) -> Chain:
    return _stop(request, "story", name)
