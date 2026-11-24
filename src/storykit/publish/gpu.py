"""ComfyUI help for the kit's thumbnails: RealESRGAN ×2 for pictures that would be enlarged too much (cached), and
re-framing — a new picture in the thumbnail's shape drawn with the story's image model from the original, leaving room
for the hook. Re-framed pictures are takes (fNNN) under export/publish-work/frames/."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Literal

import yaml
from PIL import Image
from pydantic import BaseModel, Field

from filmkit.backends import BackendError, ImageJob

from ..images import base_prompt
from ..models import Beat
from ..project import StoryProject, now, sha256_file

UPSCALE_TEMPLATE = "realesrgan_x2"


class FrameTake(BaseModel):
    take_id: str = Field(pattern=r"^f\d{3,}$")
    beat: str
    shape: Literal["thumbnail", "cover"]
    side: Literal["left", "right"]
    prompt: str
    seed: int
    created: str
    source_sha: str = ""         # sha256 of the picture it was re-framed from (a re-picked beat drops the take)


def work_dir(project: StoryProject) -> Path:
    return project.export_dir / "publish-work"


def frames_dir(project: StoryProject) -> Path:
    return work_dir(project) / "frames"


def frame_path(project: StoryProject, take_id: str) -> Path:
    return frames_dir(project) / f"{take_id}.png"


def _only(paths: list[Path], dest: Path, what: str) -> Path:
    if not paths:
        raise BackendError(f"the {what} returned no file")
    dest.parent.mkdir(parents=True, exist_ok=True)
    if Path(paths[0]) != dest:
        os.replace(paths[0], dest)
    return dest


def upscaled(project: StoryProject, backend, picture: Path) -> Path:
    key = sha256_file(picture)
    out_dir = work_dir(project) / "upscaled"
    dest = out_dir / f"{key}.png"
    if dest.is_file():
        return dest
    out_dir.mkdir(parents=True, exist_ok=True)
    with Image.open(picture) as img:
        w, h = img.size
    job = ImageJob(prompt="", negative="", seed=0, width=2 * w, height=2 * h, refs=[Path(picture)],
                   template=UPSCALE_TEMPLATE, out_dir=out_dir, stem=key[:16])
    return _only(backend.generate_image(job), dest, "upscaler")


def frame_source(project: StoryProject, take_id: str) -> str | None:
    """The sha256 of the picture take `take_id` was re-framed from (None when its record is gone or predates it)."""
    path = frames_dir(project) / f"{take_id}.yaml"
    if not path.is_file():
        return None
    try:
        rec = FrameTake.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
    except (OSError, yaml.YAMLError, ValueError):
        return None
    return rec.source_sha or None


def reframe(project: StoryProject, backend, beat: Beat, picture: Path, shape: str, side: str) -> tuple[str, Path]:
    story = project.story
    long, short = story.images.long_side, story.images.short_side
    width, height = (long, short) if shape == "thumbnail" else (short, long)
    where = f"{side} part" if shape == "thumbnail" else "lower part"
    prompt = (base_prompt(story, beat, project.cast())
              + f" Leave clear, uncluttered space on the {where} of the picture for a title.")
    folder = frames_dir(project)
    folder.mkdir(parents=True, exist_ok=True)
    attempt = 1 + sum(1 for t in project.records(folder, FrameTake) if t.beat == beat.id and t.shape == shape)
    seed = int(hashlib.sha256(f"{beat.id}:{shape}:{attempt}".encode()).hexdigest()[:8], 16)
    take_id = project.next_id(folder, "f")
    job = ImageJob(prompt=prompt, negative=story.negative, seed=seed, width=width, height=height,
                   refs=[Path(picture)], template=story.images.template, out_dir=folder, stem=take_id)
    path = _only(backend.generate_image(job), frame_path(project, take_id), "image backend")
    rec = FrameTake(take_id=take_id, beat=beat.id, shape=shape, side=side, prompt=prompt, seed=seed, created=now(),
                    source_sha=sha256_file(picture) or "")
    project.write_record(folder, rec, take_id)
    return take_id, path
