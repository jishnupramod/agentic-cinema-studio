"""GET /api/stories/{name}[/beats/{beat}|/render]: read-only story views."""
from __future__ import annotations

from fastapi import APIRouter, Request

from .projects import find, load_story, running_targets
from .views import story as views

router = APIRouter()


def _load(request: Request, name: str):
    ref = find(request.app.state.root, "story", name)
    return ref, load_story(ref)


@router.get("/api/stories/{name}")
def story(name: str, request: Request):
    ref, project = _load(request, name)
    return views.story_view(ref, project, running_targets(request, "story", name))


@router.get("/api/stories/{name}/render")
def render(name: str, request: Request):
    ref, project = _load(request, name)
    return views.render_view(ref, project)


@router.get("/api/stories/{name}/beats/{beat}")
def beat(name: str, beat: str, request: Request):
    ref, project = _load(request, name)
    return views.beat_detail(ref, project, beat)
