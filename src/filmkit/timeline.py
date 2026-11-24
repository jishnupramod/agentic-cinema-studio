"""Where each shot sits on the film's timeline, in frames at film.fps — the single source for the FCPXML export, the
preview and sound placement. An approved clip lasts round(frames × film.fps / clip fps) frames; a shot without one
lasts round(duration × film.fps) frames."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .media import probe_video
from .models import Shot
from .project import Project, ProjectError


@dataclass(frozen=True)
class ShotSpan:
    shot: Shot
    start_f: int
    length_f: int
    fps: int
    video: Path | None

    @property
    def start(self) -> float:
        return self.start_f / self.fps

    @property
    def length(self) -> float:
        return self.length_f / self.fps

    @property
    def end(self) -> float:
        return (self.start_f + self.length_f) / self.fps


@dataclass(frozen=True)
class FilmTimeline:
    spans: list[ShotSpan]
    fps: int

    @property
    def total_f(self) -> int:
        return self.spans[-1].start_f + self.spans[-1].length_f if self.spans else 0

    @property
    def total(self) -> float:
        return self.total_f / self.fps

    def span(self, shot_id: str) -> ShotSpan | None:
        return next((s for s in self.spans if s.shot.id == shot_id), None)

    def index(self, shot_id: str) -> int | None:
        return next((i for i, s in enumerate(self.spans) if s.shot.id == shot_id), None)


def build_film_timeline(project: Project) -> FilmTimeline:
    fps = project.film.fps
    spans: list[ShotSpan] = []
    offset = 0
    for shot in project.shots:
        video = None
        if shot.approved.video:
            try:
                video = project.take_file(shot.id, shot.approved.video)
            except ProjectError:
                video = None
        if video is not None and video.exists():
            frames, clip_fps = probe_video(video)
            length = round(frames * fps / clip_fps)
        else:
            video = None
            length = round(shot.duration * fps)
        spans.append(ShotSpan(shot, offset, length, fps, video))
        offset += length
    return FilmTimeline(spans, fps)
