"""The studio's view of a story's YouTube kit: publish.yaml, the assembled text, the thumbnails and their states."""
from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, ConfigDict
from storykit.project import StoryError
from storykit.publish.build import KIT_DIR, assembled_description
from storykit.publish.model import (DESCRIPTION_MAX, HASHTAGS_MAX, HOOK_CHARS, TAGS_MAX, TITLE_MAX, load_publish,
                                    tags_text)
from storykit.publish.text import CHECKLIST
from storykit.stages import kit_is_fresh, thumbnail_problems
from storykit.timeline import _picked_image

from ..media import media_url
from ..projects import ProjectRef, load_story


class PublishView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    exists: bool
    plan: dict | None
    limits: dict
    assembled: dict | None
    assembled_error: str | None
    description_length: int
    notes: list[str]
    fresh: bool
    thumbnails: list[dict]
    pictures: list[dict]
    checklist: list[str]
    folder: str                 # the kit's folder, relative to the story folder (for Show in Finder)
    files: list[dict]           # {label, path (relative to the story folder), exists}: what the checklist uploads


def _url(ref: ProjectRef, path: Path | None) -> str | None:
    """The media URL of an existing file, with its mtime so a rebuilt image refreshes."""
    if path is None or not path.is_file():
        return None
    url = media_url(ref, path)
    return f"{url}?v={path.stat().st_mtime_ns}" if url else None


def _notes(kit_md: Path) -> list[str]:
    """The bullets of kit.md's Notes section (the last one, so a description can't confuse it)."""
    if not kit_md.is_file():
        return []
    _, found, rest = kit_md.read_text(encoding="utf-8").rpartition("\n## Notes\n")
    if not found:
        return []
    return [line[2:] for line in rest.split("\n## ", 1)[0].splitlines() if line.startswith("- ")]


def _files(p) -> tuple[str, list[dict]]:
    export = p.export_dir.name
    kit = f"{export}/{KIT_DIR}"
    named = [("Video", f"{export}/story.mp4"), ("Captions", f"{export}/captions.srt"), ("Title", f"{kit}/title.txt"),
             ("Description", f"{kit}/description.txt"), ("Tags", f"{kit}/tags.txt")]
    return kit, [{"label": label, "path": rel, "exists": (p.root / rel).is_file()} for label, rel in named]


def publish_view(ref: ProjectRef) -> PublishView:
    p = load_story(ref)
    limits = {"title": TITLE_MAX, "description": DESCRIPTION_MAX, "tags": TAGS_MAX, "hashtags": HASHTAGS_MAX,
              "hook_chars": HOOK_CHARS}
    plan = load_publish(p)
    folder, files = _files(p)
    board = p.storyboard()
    pictures = []
    for b in (board.beats if board else []):
        if b.kind == "image":
            url = _url(ref, _picked_image(p, b))
            if url:
                pictures.append({"beat": b.id, "url": url})
    if plan is None:
        return PublishView(exists=False, plan=None, limits=limits, assembled=None, assembled_error=None,
                           description_length=0, notes=[], fresh=False, thumbnails=[], pictures=pictures,
                           checklist=CHECKLIST, folder=folder, files=files)
    try:
        description, error = assembled_description(p, plan), None
    except StoryError as e:                      # the timeline can't be built yet (e.g. a beat has no picture)
        description, error = plan.description, str(e)
    kit = p.export_dir / KIT_DIR
    problems = thumbnail_problems(p, board, plan) if board else [None] * len(plan.thumbnails)
    thumbs = [{"n": n, "beat": t.beat, "hook": t.hook, "side": t.side, "status": t.status, "reason": t.reason,
               "cover_status": t.cover_status, "cover_reason": t.cover_reason, "problem": problem,
               "image": _url(ref, kit / f"thumbnail-{n}.jpg"), "cover": _url(ref, kit / f"cover-{n}.jpg")}
              for (n, t), problem in zip(enumerate(plan.thumbnails, 1), problems)]
    return PublishView(exists=True, plan=plan.model_dump(), limits=limits,
                       assembled={"title": plan.title, "description": description, "tags": tags_text(plan.tags)},
                       assembled_error=error, description_length=len(description),
                       notes=_notes(kit / "kit.md"), fresh=kit_is_fresh(p), thumbnails=thumbs, pictures=pictures,
                       checklist=CHECKLIST, folder=folder, files=files)
