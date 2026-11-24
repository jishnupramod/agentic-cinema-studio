"""GET /api/films/{name}[/shots/{shot}|/preview]: read-only film views."""
from __future__ import annotations

from fastapi import APIRouter, Request

from .projects import find, load_film_readonly, running_targets
from .views import film as views

router = APIRouter()


def _load(request: Request, name: str):
    ref = find(request.app.state.root, "film", name)
    return ref, load_film_readonly(ref)


@router.get("/api/films/{name}")
def film(name: str, request: Request):
    ref, project = _load(request, name)
    return views.film_view(ref, project, running_targets(request, "film", name))


@router.get("/api/films/{name}/preview")
def preview(name: str, request: Request):
    ref, project = _load(request, name)
    return views.preview_view(ref, project)


@router.get("/api/films/{name}/shots/{shot}")
def shot(name: str, shot: str, request: Request):
    ref, project = _load(request, name)
    return views.shot_detail(ref, project, shot)
