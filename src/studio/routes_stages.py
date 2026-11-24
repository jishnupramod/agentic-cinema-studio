"""GET /api/films/{name}/stages and /api/stories/{name}/stages: the pipeline's stages and the next step."""
from __future__ import annotations

from fastapi import APIRouter, Request

from .projects import find, load_film_readonly, load_story
from .views import stages as views

router = APIRouter()


def _jobs(request: Request) -> list:
    runner = getattr(request.app.state, "runner", None)
    return list(runner.jobs()) if runner is not None else []


def _chain(request: Request, kind: str, name: str):
    chains = getattr(request.app.state, "chains", None)
    return chains.get(kind, name) if chains is not None else None


@router.get("/api/films/{name}/stages")
def film_stages(name: str, request: Request):
    ref = find(request.app.state.root, "film", name)
    return views.film_stages(ref, load_film_readonly(ref), _jobs(request), _chain(request, "film", name))


@router.get("/api/stories/{name}/stages")
def story_stages(name: str, request: Request):
    ref = find(request.app.state.root, "story", name)
    return views.story_stages(ref, load_story(ref), _jobs(request), _chain(request, "story", name))
