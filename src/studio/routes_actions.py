"""POST quick actions: approve a take or pick one, answering with the refreshed detail."""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict

from . import actions
from .projects import find, running_targets

router = APIRouter()


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class FilmApprove(_Body):
    kind: Literal["keyframe", "video", "dialogue"]
    shot: str
    take: str
    force: bool = False


class CastApprove(_Body):
    what: Literal["sheet", "voice"]
    take: str
    force: bool = False


class CuePick(_Body):
    take: str
    force: bool = False


class StoryPick(_Body):
    what: Literal["image", "line"]
    beat: str
    take: str
    line: int | None = None


def _mark(request: Request, kind: str, name: str, cue: str, result: dict) -> dict:
    result["detail"].row.running = cue in running_targets(request, kind, name)
    return result


def _ref(request: Request, kind: str, name: str):
    return find(request.app.state.root, kind, name)


@router.post("/api/films/{name}/approve")
def film_approve(name: str, body: FilmApprove, request: Request):
    return actions.film_approve(_ref(request, "film", name), body.kind, body.shot, body.take, body.force)


@router.post("/api/films/{name}/cast/{token}/approve")
def film_cast_approve(name: str, token: str, body: CastApprove, request: Request):
    ref = _ref(request, "film", name)
    if body.what == "sheet":
        return actions.film_sheet(ref, token, body.take)
    return actions.film_voice(ref, token, body.take, body.force)


@router.post("/api/films/{name}/sound/{cue}/pick")
def film_sound_pick(name: str, cue: str, body: CuePick, request: Request):
    return _mark(request, "film", name, cue,
                 actions.film_sound_pick(_ref(request, "film", name), cue, body.take, body.force))


@router.post("/api/stories/{name}/pick")
def story_pick(name: str, body: StoryPick, request: Request):
    return actions.story_pick(_ref(request, "story", name), body.what, body.beat, body.take, body.line)


@router.post("/api/stories/{name}/cast/{cid}/approve")
def story_cast_approve(name: str, cid: str, body: CastApprove, request: Request):
    ref = _ref(request, "story", name)
    if body.what == "sheet":
        return actions.story_sheet(ref, cid, body.take)
    return actions.story_voice(ref, cid, body.take, body.force)


@router.post("/api/stories/{name}/music/{cue}/pick")
def story_music_pick(name: str, cue: str, body: CuePick, request: Request):
    return _mark(request, "story", name, cue,
                 actions.story_music_pick(_ref(request, "story", name), cue, body.take, body.force))


@router.post("/api/stories/{name}/sound/{cue}/pick")
def story_sound_pick(name: str, cue: str, body: CuePick, request: Request):
    return _mark(request, "story", name, cue,
                 actions.story_sound_pick(_ref(request, "story", name), cue, body.take, body.force))
