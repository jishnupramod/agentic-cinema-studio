"""GET /api/films/{name}/sound[/{cue}], /api/stories/{name}/sound[/{cue}], /api/stories/{name}/music[/{cue}]:
read-only sound and music views."""
from __future__ import annotations

from fastapi import APIRouter, Request

from .projects import find, load_film_readonly, load_story, running_targets
from .views import sound as views

router = APIRouter()


def _mark_list(view, running: set[str]):
    for row in view.cues:
        row.running = row.id in running
    return view


def _mark_cue(view, running: set[str]):
    view.row.running = view.row.id in running
    return view


def _film(request: Request, name: str):
    ref = find(request.app.state.root, "film", name)
    return ref, load_film_readonly(ref)


def _story(request: Request, name: str):
    ref = find(request.app.state.root, "story", name)
    return ref, load_story(ref)


@router.get("/api/films/{name}/sound")
def film_sound(name: str, request: Request):
    return _mark_list(views.film_sound(*_film(request, name)), running_targets(request, "film", name))


@router.get("/api/films/{name}/sound/{cue}")
def film_sound_cue(name: str, cue: str, request: Request):
    return _mark_cue(views.film_sound_cue(*_film(request, name), cue), running_targets(request, "film", name))


@router.get("/api/stories/{name}/sound")
def story_sound(name: str, request: Request):
    return _mark_list(views.story_sound(*_story(request, name)), running_targets(request, "story", name))


@router.get("/api/stories/{name}/sound/{cue}")
def story_sound_cue(name: str, cue: str, request: Request):
    return _mark_cue(views.story_sound_cue(*_story(request, name), cue), running_targets(request, "story", name))


@router.get("/api/stories/{name}/music")
def story_music(name: str, request: Request):
    return _mark_list(views.story_music(*_story(request, name)), running_targets(request, "story", name))


@router.get("/api/stories/{name}/music/{cue}")
def story_music_cue(name: str, cue: str, request: Request):
    return _mark_cue(views.story_music_cue(*_story(request, name), cue), running_targets(request, "story", name))
