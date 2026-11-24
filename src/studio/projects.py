"""Find the film and story projects under a root, and summarise each for the project list."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal

from filmkit.project import Project, ProjectError
from storykit.models import ImageTake
from storykit.project import StoryProject

Kind = Literal["film", "story"]
_LAYOUT: tuple[tuple[Kind, str, str], ...] = (("film", "films", "film.yaml"), ("story", "stories", "story.yaml"))


class NotFound(Exception):
    """A project (or a file in one) that does not exist or may not be served."""


@dataclass(frozen=True)
class ProjectRef:
    kind: Kind
    name: str
    path: Path

    @property
    def manifest(self) -> Path:
        return self.path / ("film.yaml" if self.kind == "film" else "story.yaml")


@dataclass
class ProjectSummary:
    kind: str
    name: str
    title: str
    thumb: str | None
    status_line: str
    modified: float
    next: str = ""
    beats: int | None = None        # a story's beats (None for films and stories without a storyboard)
    minutes: float | None = None    # a story's length in minutes (None for films)
    needs_you: bool = False         # the next step is waiting on the user

    def to_dict(self) -> dict:
        return asdict(self)


def discover(root: Path) -> list[ProjectRef]:
    out: list[ProjectRef] = []
    for kind, folder, manifest in _LAYOUT:
        base = Path(root) / folder
        if not base.is_dir():
            continue
        for d in sorted(base.iterdir(), key=lambda p: p.name):
            if d.name.startswith(".") or not d.is_dir() or not (d / manifest).is_file():
                continue
            out.append(ProjectRef(kind, d.name, d))
    return sorted(out, key=lambda r: (r.name, r.kind))


def find(root: Path, kind: str, name: str) -> ProjectRef:
    if kind not in ("film", "story"):
        raise NotFound(f"unknown project kind '{kind}'")
    for ref in discover(root):
        if ref.kind == kind and ref.name == name:
            return ref
    raise NotFound(f"no {kind} named '{name}'")


def load_film(ref: ProjectRef) -> Project:
    return Project.load(ref.path)


def load_film_readonly(ref: ProjectRef) -> Project:
    """The film for views: loading and listing takes never creates folders in the project."""
    return _ReadOnlyProject.load(ref.path)


def running_targets(request, kind: str, name: str) -> set[str]:
    """Ids of the shots/beats/cues with a running or queued job on this project (empty without a job runner)."""
    runner = getattr(request.app.state, "runner", None)
    fn = getattr(runner, "running_targets", None)
    return set(fn(kind, name)) if fn else set()


def project_busy(request, kind: str, name: str) -> bool:
    """Whether a job is queued or running on this project, or its Run all chain is going."""
    runner_busy = getattr(getattr(request.app.state, "runner", None), "busy", None)
    chains = getattr(request.app.state, "chains", None)
    return bool((runner_busy and runner_busy(kind, name)) or (chains and chains.is_running(kind, name)))


def load_story(ref: ProjectRef) -> StoryProject:
    return StoryProject.load(ref.path)


def _rel(ref: ProjectRef, path: Path) -> str | None:
    from .media import media_url
    return media_url(ref, path)


class _ReadOnlyProject(Project):
    """Project whose take_dir never creates folders: listing must not touch the project tree (a watcher would
    see the new folders as changes). A missing take folder simply has no takes."""

    def take_dir(self, shot_id: str, kind: str) -> Path:
        return self.root / "takes" / shot_id / kind


def _film_summary(ref: ProjectRef) -> tuple[str, str | None, str]:
    p = load_film_readonly(ref)
    shots = p.shots
    done = sum(1 for s in shots if s.status.value == "approved")
    line = f"{done}/{len(shots)} shots approved"
    if p.film.sound.enabled:
        from filmkit.sound.status import sound_summary, summary_line
        line += " · " + summary_line(sound_summary(p))
    thumb = None
    for s in shots:
        if s.approved.keyframe:
            try:
                f = p.take_file(s.id, s.approved.keyframe)
            except ProjectError:
                continue
            if f.is_file():
                thumb = _rel(ref, f)
                break
    return p.film.title, thumb, line


def _story_summary(ref: ProjectRef) -> tuple[str, str | None, str, int | None, float]:
    p = load_story(ref)
    board = p.storyboard()
    beats = board.beats if board else []
    image_beats = [b for b in beats if b.kind == "image"]
    with_picture = sum(1 for b in image_beats if b.image)
    lines = [ln for b in beats for ln in b.lines]
    voiced = sum(1 for ln in lines if ln.take)
    thumb = None
    for b in image_beats:
        if not b.image:
            continue
        take = next((t for t in p.records(p.beat_images_dir(b.id), ImageTake) if t.take_id == b.image), None)
        f = p.beat_images_dir(b.id) / take.file if take and take.file else None
        if f and f.is_file():
            thumb = _rel(ref, f)
            break
    line = f"{with_picture}/{len(image_beats)} beats with a picture · {voiced}/{len(lines)} lines voiced"
    return p.story.title, thumb, line, (len(beats) if board else None), p.story.minutes


def _next_label(ref: ProjectRef) -> tuple[str, bool]:
    """A short label of the project's next step, computed read-only with the library's next_step, and whether that
    step is waiting on the user."""
    if ref.kind == "film":
        from filmkit.stages import next_step, stages
        project = load_film_readonly(ref)
    else:
        from storykit.stages import next_step, stages
        project = load_story(ref)
    nxt = next_step(project)
    if nxt.stage is None:
        return "All done", False
    label = next((s.label for s in stages(project) if s.id == nxt.stage), nxt.stage)
    if nxt.needs_you:
        return f"Needs you: {label}", True
    return (f"Next: {label}" if nxt.command else f"Blocked: {label}"), False


def summarize(ref: ProjectRef) -> ProjectSummary:
    try:
        mtime = ref.manifest.stat().st_mtime
    except OSError:
        mtime = 0.0
    beats: int | None = None
    minutes: float | None = None
    try:
        if ref.kind == "film":
            title, thumb, line = _film_summary(ref)
        else:
            title, thumb, line, beats, minutes = _story_summary(ref)
    except Exception as e:  # a broken project must still be listed, so the user can find and fix it
        return ProjectSummary(ref.kind, ref.name, ref.name, None, f"cannot load: {e}", mtime, "")
    try:
        nxt, needs_you = _next_label(ref)
    except Exception:       # a next step that fails to compute must not hide a project that loads
        nxt, needs_you = "", False
    return ProjectSummary(ref.kind, ref.name, title, thumb, line, mtime, nxt, beats, minutes, needs_you)
