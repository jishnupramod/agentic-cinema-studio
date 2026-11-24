"""publish.yaml — the editable source of a story's YouTube kit — and the limits YouTube puts on what it holds."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Callable, Literal, Mapping

import pydantic
import yaml
from pydantic import BaseModel, ConfigDict, Field

from filmkit.editcore import EditInvalid, apply_patch, check_request, field_errors, read_mapping, write_mapping
from filmkit.project import atomic_write_text, file_lock

from ..project import StoryError, StoryProject, _dump, _parse

TITLE_MAX = 100
DESCRIPTION_MAX = 5000
TAGS_MAX = 500
HASHTAGS_MAX = 3
ALTERNATES_MAX = 2
HOOK_CHARS = 28
HOOK_WORDS = (2, 5)
SHAPES = ("thumbnail", "cover")
DEFAULT_CREDITS = "Narration, pictures and music made with AI tools."
_HASHTAG = re.compile(r"^[^\s#<>]+$")
NO_BRACKETS = "YouTube doesn't allow < or >"
EDIT_PATHS: tuple[str, ...] = (("title", "alternates", "description", "tags", "hashtags", "credits")
                               + tuple(f"thumbnails.{n}.{k}" for n in (1, 2, 3) for k in ("beat", "hook", "side")))
BUILD_FIELDS = ("frame", "cover_frame", "status", "cover_status", "reason", "cover_reason", "checked", "cover_checked")
Shape = Literal["thumbnail", "cover"]
Status = Literal["ok", "needs_you"]


class ThumbPick(BaseModel):
    model_config = ConfigDict(extra="forbid")

    beat: str = Field(pattern=r"^b\d{3,}$")
    hook: str
    side: Literal["left", "right"] = "left"
    frame: str | None = Field(default=None, pattern=r"^f\d{3,}$")
    cover_frame: str | None = Field(default=None, pattern=r"^f\d{3,}$")
    status: Status = "ok"
    cover_status: Status = "ok"
    reason: str = ""
    cover_reason: str = ""
    checked: str = ""            # fingerprint of the image the brain check last judged
    cover_checked: str = ""

    def _key(self, shape: Shape, name: str) -> str:
        return name if shape == "thumbnail" else f"cover_{name}"

    def frame_of(self, shape: Shape) -> str | None:
        return getattr(self, self._key(shape, "frame"))

    def status_of(self, shape: Shape) -> str:
        return getattr(self, self._key(shape, "status"))

    def reason_of(self, shape: Shape) -> str:
        return getattr(self, self._key(shape, "reason"))

    def checked_of(self, shape: Shape) -> str:
        return getattr(self, self._key(shape, "checked"))

    def set_state(self, shape: Shape, **values) -> None:
        for name, value in values.items():
            setattr(self, self._key(shape, name), value)


class PublishPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str
    alternates: list[str] = Field(default_factory=list)
    description: str = ""
    tags: list[str] = Field(default_factory=list)
    hashtags: list[str] = Field(default_factory=list)
    credits: str = ""
    drafted_from: str = ""       # the script hash the text was drafted from
    thumbnails: list[ThumbPick]


def publish_path(project: StoryProject) -> Path:
    return project.root / "publish.yaml"


def load_publish(project: StoryProject) -> PublishPlan | None:
    loaded = read_publish(project)
    return loaded[0] if loaded else None


def read_publish(project: StoryProject) -> tuple[PublishPlan, str] | None:
    """publish.yaml parsed, with the text it was parsed from (so a build can tell whether it was edited meanwhile)."""
    path = publish_path(project)
    if not path.is_file():
        return None
    try:
        text = path.read_text(encoding="utf-8")
        data = yaml.safe_load(text)
    except OSError as e:
        raise StoryError(f"cannot read {path}: {e}") from e
    except yaml.YAMLError as e:
        raise StoryError(f"invalid YAML in {path}: {e}") from e
    return _parse(PublishPlan, data, path), text


def save_publish(project: StoryProject, plan: PublishPlan, *, keep_prev: bool = False) -> None:
    path = publish_path(project)
    with file_lock(path):
        if keep_prev and path.is_file():
            atomic_write_text(project.root / "publish.prev.yaml", path.read_text(encoding="utf-8"))
        atomic_write_text(path, _dump(plan))


def merge_build_state(text: str, plan: PublishPlan) -> dict | None:
    """publish.yaml as edited during a build (`text`), with the build's own fields (BUILD_FIELDS) taken from `plan`
    for each thumbnail that still shows the same beat. None when the edited file isn't a valid plan."""
    try:
        data = yaml.safe_load(text)
        PublishPlan.model_validate(data)
    except (yaml.YAMLError, pydantic.ValidationError):
        return None
    for now, built in zip(data["thumbnails"], plan.thumbnails):
        if now.get("beat") == built.beat:
            now.update({name: getattr(built, name) for name in BUILD_FIELDS})
    return data


def beat_problem(n: int, beat: str, pictures: Mapping[str, Path | None]) -> str | None:
    """Why thumbnail n can't be drawn from `beat`; `pictures` maps every storyboard beat to its chosen picture (None
    for a card or a beat without one)."""
    if beat not in pictures:
        return f"thumbnail {n}: beat {beat} no longer exists — pick another picture"
    if pictures[beat] is None:
        return f"thumbnail {n}: {beat} has no chosen picture"
    return None


def tags_text(tags: list[str]) -> str:
    return ", ".join(tags)


def tags_length(tags: list[str]) -> int:
    """The length YouTube measures against its 500: the tags joined with ", ", plus the quotes it puts around a tag
    with a space."""
    return len(tags_text(tags)) + 2 * sum(1 for t in tags if " " in t.strip())


def hook_problem(hook: str) -> str | None:
    words = len(hook.split())
    if not HOOK_WORDS[0] <= words <= HOOK_WORDS[1]:
        return f"a hook is 2–5 words ({words} now)"
    if len(hook.strip()) > HOOK_CHARS:
        return f"a hook is at most {HOOK_CHARS} characters ({len(hook.strip())} now)"
    return None


def _angle_brackets(text: str) -> bool:
    return "<" in text or ">" in text


def plan_problems(plan: PublishPlan, description_text: str | None = None) -> dict[str, str]:
    """Field → problem, for everything YouTube would refuse. `description_text` is the assembled description (with
    chapters, sources, credits and hashtags); without it the plain description is measured."""
    out: dict[str, str] = {}
    if not plan.title.strip():
        out["title"] = "can't be blank"
    elif len(plan.title) > TITLE_MAX:
        out["title"] = f"{len(plan.title)} characters — YouTube allows {TITLE_MAX}"
    elif _angle_brackets(plan.title):
        out["title"] = NO_BRACKETS
    if len(plan.alternates) > ALTERNATES_MAX:
        out["alternates"] = f"at most {ALTERNATES_MAX} alternate titles"
    for i, alt in enumerate(plan.alternates, 1):
        if len(alt) > TITLE_MAX or not alt.strip() or _angle_brackets(alt):
            out[f"alternates.{i}"] = f"a title is 1–{TITLE_MAX} characters, without < or >"
    text = description_text if description_text is not None else plan.description
    if _angle_brackets(plan.credits):
        out["credits"] = NO_BRACKETS
    if len(text) > DESCRIPTION_MAX:
        out["description"] = (f"{len(text)} characters with chapters, sources and credits — YouTube allows "
                              f"{DESCRIPTION_MAX}")
    elif _angle_brackets(plan.description):
        out["description"] = NO_BRACKETS
    elif _angle_brackets(text) and "credits" not in out:      # from a chapter title or a source title
        out["description"] = f"{NO_BRACKETS} — a chapter title or a source has one"
    if any(not t.strip() for t in plan.tags):
        out["tags"] = "a tag can't be blank"
    elif any(_angle_brackets(t) for t in plan.tags):
        out["tags"] = NO_BRACKETS
    elif tags_length(plan.tags) > TAGS_MAX:
        out["tags"] = (f"{tags_length(plan.tags)} characters (counting the quotes YouTube adds around tags with "
                       f"spaces) — YouTube allows {TAGS_MAX}")
    if len(plan.hashtags) > HASHTAGS_MAX:
        out["hashtags"] = f"at most {HASHTAGS_MAX} hashtags"
    elif any(not _HASHTAG.match(h) for h in plan.hashtags):
        out["hashtags"] = "a hashtag has no spaces, no < or > and no # (it is added for you)"
    if not 1 <= len(plan.thumbnails) <= 3:
        out["thumbnails"] = "1–3 thumbnails"
    elif len({t.beat for t in plan.thumbnails}) != len(plan.thumbnails):
        out["thumbnails"] = "each thumbnail needs a different picture"
    for i, t in enumerate(plan.thumbnails, 1):
        problem = hook_problem(t.hook)
        if problem:
            out[f"thumbnails.{i}.hook"] = problem
    return out


def edit_publish(project: StoryProject, set_: dict, expect: dict, *,
                 assembled: Callable[[PublishPlan], str] | None = None) -> list[str]:
    """Apply a studio edit (set/expect, as the other editors) to publish.yaml under its lock; returns what changed."""
    check_request(set_, expect, EDIT_PATHS)
    path = publish_path(project)
    if not path.is_file():
        raise StoryError("no publish.yaml yet — run Publish first")
    with file_lock(path):
        data = read_mapping(path)
        changed = apply_patch(data, set_, expect)
        if not changed:
            return []
        for path_ in changed:      # a new picture drops the old re-frame and its verdicts
            parts = path_.split(".")
            if len(parts) == 3 and parts[0] == "thumbnails" and parts[2] == "beat":
                thumb = data["thumbnails"][int(parts[1]) - 1]
                thumb.update(frame=None, cover_frame=None, status="ok", cover_status="ok", reason="", cover_reason="")
        try:
            plan = PublishPlan.model_validate(data)
        except pydantic.ValidationError as e:
            raise EditInvalid(field_errors(e)) from e
        problems = plan_problems(plan, assembled(plan) if assembled else None)
        if problems:
            raise EditInvalid(problems)
        write_mapping(path, data)
    return changed
