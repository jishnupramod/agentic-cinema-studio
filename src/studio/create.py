"""Create a film or a story from the studio's New project form: validate the request, build the project in a hidden
temporary folder, then rename it into place, so the project list and the watcher never see a half-made project."""
from __future__ import annotations

import os
import re
import shutil
import uuid
from pathlib import Path

from filmkit.editcore import EditInvalid
from filmkit.project import file_lock
from filmkit.scaffold import init_project
from storykit.models import Story
from storykit.scaffold import new_story
from storykit.script_check import check_script

from .actions import Refused

NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_FOLDER = {"film": "films", "story": "stories"}
_FILM_KEYS = {"kind", "title", "name", "script"}
_STORY_KEYS = {"kind", "title", "name", "topic", "script", "aspect", "minutes", "style", "music", "sound", "force"}
SHOWN_PROBLEMS = 25


class ScriptCheckFailed(Exception):
    """A story script that would break the storyboard (see storykit.script_check); answered as 422 with the list,
    so the form can show it and offer Create anyway (`force`)."""

    def __init__(self, problems: list[tuple[int, str]]):
        self.problems = problems
        n = len(problems)
        super().__init__(f"the script has {n} problem{'' if n == 1 else 's'} that would break the storyboard")

    def to_json(self) -> dict:
        return {"error": str(self), "fields": {"script": f"{self} — see the list below"},
                "script_problems": [{"line": n, "message": m} for n, m in self.problems[:SHOWN_PROBLEMS]],
                "more": max(0, len(self.problems) - SHOWN_PROBLEMS)}


def text_field(body: dict, key: str, fields: dict, *, required: bool = True, limit: int | None = None) -> str | None:
    v = body.get(key)
    if v is None:
        if required:
            fields[key] = "required"
        return None
    if not isinstance(v, str):
        fields[key] = "must be text"
        return None
    if required and not v.strip():
        fields[key] = "can't be blank"
        return None
    if limit and len(v) > limit:
        fields[key] = f"at most {limit} characters"
        return None
    return v


def validate(body) -> dict:
    """The cleaned request, or EditInvalid with every bad field."""
    if not isinstance(body, dict) or not isinstance(body.get("kind"), str) or body["kind"] not in _FOLDER:
        raise EditInvalid({"kind": "must be film or story"})
    kind, fields = body["kind"], {}
    for key in sorted(set(body) - (_FILM_KEYS if kind == "film" else _STORY_KEYS)):
        fields[key] = "unknown field"
    title = text_field(body, "title", fields, limit=200)
    name = body.get("name")
    if not isinstance(name, str) or not NAME_RE.fullmatch(name):
        fields["name"] = "letters, digits, dots, dashes and underscores; starts with a letter or digit; at most 64"
    out = {"kind": kind, "title": title.strip() if title else title, "name": name}
    if kind == "film":
        out["script"] = text_field(body, "script", fields)
    else:
        has_topic, has_script = body.get("topic") is not None, body.get("script") is not None
        if has_topic == has_script:
            fields["source"] = "give a topic or a script"
        else:
            key = "topic" if has_topic else "script"
            out[key] = text_field(body, key, fields)
        out |= story_settings(body, fields)
    if fields:
        raise EditInvalid(fields)
    if kind == "story" and out.get("script") is not None and not body.get("force", False):
        check_story_script(out["script"])
    return out


def story_settings(body: dict, fields: dict) -> dict:
    """A story's aspect, minutes, style and music/sound switches (defaults filled in); bad ones go into `fields`.
    Also checks `force`. Shared by Create and the story inputs editor."""
    aspect = body.get("aspect", "16:9")
    if aspect not in ("16:9", "9:16"):
        fields["aspect"] = "16:9 or 9:16"
    minutes = body.get("minutes", 5)
    if isinstance(minutes, bool) or not isinstance(minutes, (int, float)) or not 0 < minutes <= 60:
        fields["minutes"] = "a number of minutes above 0, at most 60"
    style = body.get("style", "")
    if not isinstance(style, str):
        fields["style"] = "must be text"
    for key in ("music", "sound"):
        if not isinstance(body.get(key, True), bool):
            fields[key] = "must be true or false"
    if not isinstance(body.get("force", False), bool):
        fields["force"] = "must be true or false"
    return {"aspect": aspect, "minutes": minutes, "style": style,
            "music": body.get("music", True), "sound": body.get("sound", True)}


def check_story_script(text: str, pace: str | None = None) -> None:
    """ScriptCheckFailed when the script would break the storyboard at `pace` (a new story's pace by default)."""
    problems = check_script(text, pace or Story.model_fields["pace"].default)
    if problems:
        raise ScriptCheckFailed(problems)


def create_project(root: Path, body) -> dict:
    req = validate(body)
    kind, name = req["kind"], req["name"]
    folder = Path(root) / _FOLDER[kind]
    folder.mkdir(parents=True, exist_ok=True)
    (Path(root) / ".studio").mkdir(exist_ok=True)
    with file_lock(Path(root) / ".studio" / "create"):
        final = folder / name
        if os.path.lexists(final):
            raise Refused(f"{_FOLDER[kind]}/{name} already exists")
        tmp = folder / f".new-{name}-{uuid.uuid4().hex[:8]}"
        try:
            if kind == "film":
                init_project(tmp, req["title"], blank=True)
                script = req["script"] if req["script"].endswith("\n") else req["script"] + "\n"
                (tmp / "script.md").write_bytes(script.encode("utf-8"))
            else:
                new_story(tmp, title=req["title"], topic=req.get("topic"), script=None,
                          script_text=req.get("script"), aspect=req["aspect"], minutes=req["minutes"],
                          style=req["style"], music=req["music"], sound=req["sound"])
            os.rename(tmp, final)
        except BaseException:
            shutil.rmtree(tmp, ignore_errors=True)
            raise
    return {"kind": kind, "name": name}
