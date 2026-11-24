"""GET/PATCH a story's YouTube kit (publish.yaml) for the studio's Publish tab."""
from __future__ import annotations

from fastapi import APIRouter, Request
from storykit.project import StoryError
from storykit.publish.build import assembled_description
from storykit.publish.model import edit_publish

from .projects import find, load_story
from .routes_edit import EditBody
from .views.publish import publish_view

router = APIRouter()


def _story(request: Request, name: str):
    return find(request.app.state.root, "story", name)


@router.get("/api/stories/{name}/publish")
def get_publish(name: str, request: Request):
    return publish_view(_story(request, name))


@router.patch("/api/stories/{name}/publish")
def patch_publish(name: str, body: EditBody, request: Request):
    ref = _story(request, name)
    project = load_story(ref)

    def assembled(plan):
        try:
            return assembled_description(project, plan)
        except StoryError:                     # no timeline yet: check the plain description only
            return plan.description

    changed = edit_publish(project, body.set, body.expect, assembled=assembled)
    return {"detail": publish_view(ref), "changed": changed}
