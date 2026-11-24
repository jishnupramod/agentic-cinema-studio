from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol


class BackendError(Exception):
    pass


@dataclass
class ImageJob:
    prompt: str
    negative: str
    seed: int
    width: int
    height: int
    refs: list[Path]
    template: str
    out_dir: Path
    stem: str


@dataclass
class VideoJob:
    prompt: str
    negative: str
    seed: int
    width: int
    height: int
    frames: int
    fps: int
    start_image: Path | None
    template: str
    out_dir: Path
    stem: str
    end_image: Path | None = None


@dataclass
class TemplateInfo:
    kind: str
    max_refs: int = 0
    models: list[str] = field(default_factory=list)
    frame_multiple: int = 1
    frame_offset: int = 0
    max_frames: int = 100000
    has_start_image: bool = True
    has_end_image: bool = False


@dataclass
class Problem:
    message: str


def snap_frames(n: int, info: TemplateInfo) -> int:
    m, off = info.frame_multiple, info.frame_offset
    k = max(1, int((n - off) / m + 0.5))   # round half up (Python's round() is half-even)
    snapped = k * m + off
    while snapped > info.max_frames and k > 1:
        k -= 1
        snapped = k * m + off
    return snapped


class Backend(Protocol):
    name: str

    def check(self, templates: list[str]) -> list[Problem]: ...
    def template_info(self, template: str) -> TemplateInfo: ...
    def generate_image(self, job: ImageJob) -> list[Path]: ...
    def generate_video(self, job: VideoJob) -> list[Path]: ...
