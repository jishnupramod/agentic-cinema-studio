"""GET /api/films/{name}/cast[/{token}] and /api/stories/{name}/cast[/{cid}]: read-only cast views."""
from __future__ import annotations

from fastapi import APIRouter, Request

from .projects import find, load_film_readonly, load_story
from .views import cast as views

router = APIRouter()


def _film(request: Request, name: str):
    ref = find(request.app.state.root, "film", name)
    return ref, load_film_readonly(ref)


def _story(request: Request, name: str):
    ref = find(request.app.state.root, "story", name)
    return ref, load_story(ref)


@router.get("/api/films/{name}/cast")
def film_cast(name: str, request: Request):
    ref, project = _film(request, name)
    return views.film_cast(ref, project)


@router.get("/api/films/{name}/cast/{token}")
def film_cast_detail(name: str, token: str, request: Request):
    ref, project = _film(request, name)
    return views.film_cast_detail(ref, project, token)


@router.get("/api/stories/{name}/cast")
def story_cast(name: str, request: Request):
    ref, project = _story(request, name)
    return views.story_cast(ref, project)


@router.get("/api/stories/{name}/cast/{cid}")
def story_cast_detail(name: str, cid: str, request: Request):
    ref, project = _story(request, name)
    return views.story_cast_detail(ref, project, cid)
