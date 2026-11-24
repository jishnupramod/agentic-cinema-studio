"""PATCH (and style/settings GET): in-place edits of films (shots, bible, style, sound cues) and stories (beats,
cast, settings, music and sound cues); GET/PUT a story's inputs until its storyboard exists."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Request
from pydantic import BaseModel, ConfigDict

from . import edits, story_inputs
from .projects import find, project_busy, running_targets

router = APIRouter()


class EditBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    set: dict
    expect: dict


def _film(request: Request, name: str):
    return find(request.app.state.root, "film", name)


@router.patch("/api/films/{name}/shots/{shot}")
def patch_shot(name: str, shot: str, body: EditBody, request: Request):
    return edits.film_shot(_film(request, name), shot, body.set, body.expect, running_targets(request, "film", name))


@router.patch("/api/films/{name}/cast/{token}")
def patch_cast(name: str, token: str, body: EditBody, request: Request):
    return edits.film_cast(_film(request, name), token, body.set, body.expect,
                           running_targets(request, "film", name))


@router.get("/api/films/{name}/style")
def get_style(name: str, request: Request):
    return edits.style_detail(_film(request, name))


@router.patch("/api/films/{name}/style")
def patch_style(name: str, body: EditBody, request: Request):
    return edits.film_style(_film(request, name), body.set, body.expect)


@router.patch("/api/films/{name}/sound/{cue}")
def patch_sound(name: str, cue: str, body: EditBody, request: Request):
    return edits.film_sound(_film(request, name), cue, body.set, body.expect,
                            running_targets(request, "film", name))


def _story(request: Request, name: str):
    return find(request.app.state.root, "story", name)


@router.patch("/api/stories/{name}/beats/{beat}")
def patch_beat(name: str, beat: str, body: EditBody, request: Request):
    return edits.story_beat(_story(request, name), beat, body.set, body.expect,
                            running_targets(request, "story", name))


@router.patch("/api/stories/{name}/cast/{cid}")
def patch_story_cast(name: str, cid: str, body: EditBody, request: Request):
    return edits.story_cast(_story(request, name), cid, body.set, body.expect,
                            running_targets(request, "story", name))


@router.get("/api/stories/{name}/settings")
def get_settings(name: str, request: Request):
    return edits.settings_detail(_story(request, name))


@router.patch("/api/stories/{name}/settings")
def patch_settings(name: str, body: EditBody, request: Request):
    return edits.story_settings(_story(request, name), body.set, body.expect)


@router.patch("/api/stories/{name}/music/{cue}")
def patch_music(name: str, cue: str, body: EditBody, request: Request):
    return edits.story_music(_story(request, name), cue, body.set, body.expect,
                             running_targets(request, "story", name))


@router.patch("/api/stories/{name}/sound/{cue}")
def patch_story_sound(name: str, cue: str, body: EditBody, request: Request):
    return edits.story_sound(_story(request, name), cue, body.set, body.expect,
                             running_targets(request, "story", name))


@router.get("/api/stories/{name}/inputs")
def get_inputs(name: str, request: Request):
    return story_inputs.inputs_view(_story(request, name).path, busy=project_busy(request, "story", name))


@router.put("/api/stories/{name}/inputs")
def put_inputs(name: str, request: Request, body: Any = Body(None)):
    return story_inputs.save_inputs(_story(request, name).path, body,
                                    busy=lambda: project_busy(request, "story", name))
