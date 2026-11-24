"""Build export/publish/ from publish.yaml and the render timeline: the assembled description, title and tags, and the
thumbnails — drawn with Pillow, upscaled on ComfyUI when enlarged too much, checked by the brain (only the images that
changed) and re-framed when weak. The folder is built aside and swapped in whole; publish.yaml keeps the statuses
(merged into the file when it was edited during the build, which then leaves the kit out of date)."""
from __future__ import annotations

import hashlib
import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image

from filmkit.backends import BackendError
from filmkit.editcore import write_mapping
from filmkit.project import atomic_write_text, file_lock

from ..brain.thumbs import ThumbVerdict
from ..images import UNREACHABLE
from ..project import StoryError, StoryProject, _dump, sha256_file
from ..script import script_hash
from ..timeline import PlacedBeat, build_timeline
from ..licence import voice_licences
from . import gpu
from .model import (SHAPES, PublishPlan, beat_problem, merge_build_state, plan_problems, publish_path, read_publish,
                    tags_text)
from .text import assemble_description, chapters, kit_markdown, parse_sources
from .thumbnail import UPSCALE_OVER, HookTooLong, TooBig, draw_thumbnail, enlargement, jpeg_bytes, size_of

KIT_DIR = "publish"
COMFY_DOWN = "ComfyUI isn't running — start it and press Redo with GPU"
UPSCALE_SKIPPED = "ComfyUI isn't running — pictures were enlarged without upscaling"

Key = tuple[int, str]            # (thumbnail number, shape)


@dataclass
class KitResult:
    folder: Path
    plan: PublishPlan
    description: str
    notes: list[str] = field(default_factory=list)
    flagged: list[str] = field(default_factory=list)
    reframed: int = 0
    checked: int = 0


def assembled_description(project: StoryProject, plan: PublishPlan) -> str:
    timeline = build_timeline(project, allow_missing=True)
    return assemble_description(plan, chapters(timeline), parse_sources(project.sources_path))


def _label(n: int, shape: str) -> str:
    return f"{shape}-{n}"


class _Images:
    """Draws the thumbnails and covers and remembers their JPEG bytes by label."""

    def __init__(self, project: StoryProject, backend, notes: list[str]):
        self.project, self.backend, self.notes = project, backend, notes
        self.bytes: dict[str, bytes] = {}
        self.upscale_down = False

    @staticmethod
    def _read(n: int, shape: str, path: Path, use):
        try:
            with Image.open(path) as img:
                return use(img)
        except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as e:
            raise StoryError(f"{shape} {n}: can't read {path.name} — {e}") from e

    def picture(self, n: int, shape: str, path: Path) -> Image.Image:
        size = self._read(n, shape, path, lambda img: img.size)
        if enlargement(size, size_of(shape)) > UPSCALE_OVER and not self.upscale_down:
            try:
                path = gpu.upscaled(self.project, self.backend, path)
            except BackendError as e:
                if str(e).startswith(UNREACHABLE):
                    self.upscale_down = True
                    self.notes.append(UPSCALE_SKIPPED)
                elif (note := f"upscaling failed ({e}) — pictures were enlarged without it") not in self.notes:
                    self.notes.append(note)
        return self._read(n, shape, path, lambda img: img.convert("RGB"))

    def draw(self, n: int, shape: str, path: Path, hook: str, side: str) -> str:
        """Draw the image, keep its bytes and return its fingerprint; a StoryError names the image."""
        label = _label(n, shape)
        picture = self.picture(n, shape, path)
        try:
            self.bytes[label] = jpeg_bytes(draw_thumbnail(picture, size_of(shape), hook, side,
                                                          self.project.story.cards))
        except (HookTooLong, TooBig) as e:
            raise StoryError(f"{shape} {n}: {e}") from e
        return hashlib.sha256(self.bytes[label]).hexdigest()

    def check_copy(self, label: str) -> Path:
        """The image written to export/publish-work/check/ for the checker to open (never inside the kit)."""
        path = gpu.work_dir(self.project) / "check" / f"{label}.jpg"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(self.bytes[label])
        return path


def _target(plan: PublishPlan, target: Key | None) -> None:
    if target is None:
        return
    n, shape = target
    if not 1 <= n <= len(plan.thumbnails):
        raise StoryError(f"thumbnail {n}: there are {len(plan.thumbnails)} thumbnails")
    if shape not in SHAPES:
        raise StoryError(f"{shape}: not a thumbnail shape ({', '.join(SHAPES)})")


def _pictures(project: StoryProject, plan: PublishPlan, by_beat: dict[str, PlacedBeat],
              notes: list[str]) -> dict[str, Path]:
    """Label → the picture each image is drawn from; every problem is collected into one StoryError. A re-framed
    picture made from another picture than the beat's chosen one (the beat was re-picked) is dropped."""
    pictures = {beat_id: pb.image for beat_id, pb in by_beat.items()}
    sources: dict[str, Path] = {}
    errors: list[str] = []
    for n, t in enumerate(plan.thumbnails, 1):
        problem = beat_problem(n, t.beat, pictures)
        if problem:
            errors.append(problem)
            continue
        picture = pictures[t.beat]
        if not picture.is_file():
            errors.append(f"thumbnail {n}: the chosen picture of {t.beat} is missing")
            continue
        for shape in SHAPES:
            frame = t.frame_of(shape)
            if frame and gpu.frame_source(project, frame) != sha256_file(picture):
                t.set_state(shape, frame=None, status="ok", reason="", checked="")
                notes.append(f"{shape} {n}: the picture changed — re-framed copy dropped")
                frame = None
            path = gpu.frame_path(project, frame) if frame else picture
            if not path.is_file():
                errors.append(f"{shape} {n}: re-framed picture {frame} is missing")
                continue
            sources[_label(n, shape)] = path
    if errors:
        raise StoryError("\n".join(errors))
    return sources


def build_kit(project: StoryProject, *, backend, checker, redo: Key | None = None,
              accept: Key | None = None) -> KitResult:
    loaded = read_publish(project)
    if loaded is None:
        raise StoryError("no publish.yaml — run acs story publish")
    plan, loaded_text = loaded
    _target(plan, redo)
    _target(plan, accept)
    if accept is not None:
        plan.thumbnails[accept[0] - 1].set_state(accept[1], status="ok", reason="")

    timeline = build_timeline(project)
    chap = chapters(timeline)
    description = assemble_description(plan, chap, parse_sources(project.sources_path))
    problems = plan_problems(plan, description)
    if problems:
        raise StoryError("publish.yaml:\n" + "\n".join(f"{k}: {v}" for k, v in problems.items()))
    notes: list[str] = ["voices: " + lic.text for lic in voice_licences(project)]   # first: it matters most
    if chap.why_not:
        notes.append(f"chapters left out of the description: {chap.why_not}")
    current = script_hash(project.script_path.read_text(encoding="utf-8")) if project.script_path.is_file() else ""
    if plan.drafted_from and plan.drafted_from != current:
        notes.append("the script changed since this was drafted — redraft?")

    by_beat = {pb.beat.id: pb for pb in timeline.beats}
    sources = _pictures(project, plan, by_beat, notes)
    images = _Images(project, backend, notes)
    prints: dict[str, str] = {}
    errors: list[str] = []
    for n, t in enumerate(plan.thumbnails, 1):
        for shape in SHAPES:
            try:
                prints[_label(n, shape)] = images.draw(n, shape, sources[_label(n, shape)], t.hook, t.side)
            except StoryError as e:
                errors.append(str(e))
    if errors:
        raise StoryError("\n".join(errors))

    result = KitResult(folder=project.export_dir / KIT_DIR, plan=plan, description=description, notes=notes)
    _check_and_reframe(project, backend, checker, plan, images, prints, redo, by_beat, result)
    for n, t in enumerate(plan.thumbnails, 1):
        for shape in SHAPES:
            if t.status_of(shape) == "needs_you":
                result.flagged.append(f"{shape} {n} — {t.reason_of(shape)}")
    _write(project, plan, loaded_text, description, images.bytes,
           notes + [f"needs you: {item}" for item in result.flagged])
    return result


def _judge(project: StoryProject, checker, plan: PublishPlan, images: _Images, keys: list[Key],
           result: KitResult) -> dict[str, ThumbVerdict]:
    """One checker call for `keys` (none without a checker)."""
    if checker is None or not keys:
        return {}
    items = [(_label(n, s), images.check_copy(_label(n, s)), plan.thumbnails[n - 1].hook) for n, s in keys]
    result.checked += len(items)
    return checker.check(project.story, items)


def _reframe(project: StoryProject, backend, plan: PublishPlan, images: _Images, prints: dict[str, str],
             by_beat: dict[str, PlacedBeat], key: Key) -> bool:
    """Re-frame one image from its beat's own chosen picture and redraw it; False when ComfyUI isn't reachable."""
    n, shape = key
    t = plan.thumbnails[n - 1]
    pb = by_beat[t.beat]
    try:
        take, path = gpu.reframe(project, backend, pb.beat, pb.image, shape, t.side)
    except BackendError as e:
        if not str(e).startswith(UNREACHABLE):
            raise
        return False
    t.set_state(shape, frame=take)
    prints[_label(n, shape)] = images.draw(n, shape, path, t.hook, t.side)
    return True


def _check_and_reframe(project: StoryProject, backend, checker, plan: PublishPlan, images: _Images,
                       prints: dict[str, str], redo: Key | None, by_beat: dict[str, PlacedBeat],
                       result: KitResult) -> None:
    """Check the changed images (and the redo target) in one call, re-frame the weak ones and the redo target, check
    the re-framed ones in one more call and keep the better of each pair. Sets status, reason, frame and `checked`."""
    keys = [(n, shape) for n in range(1, len(plan.thumbnails) + 1) for shape in SHAPES]
    todo = [k for k in keys if checker is not None
            and (prints[_label(*k)] != plan.thumbnails[k[0] - 1].checked_of(k[1]) or k == redo)]
    first = _judge(project, checker, plan, images, todo, result)
    targets = [k for k in todo if first[_label(*k)].verdict == "weak"]
    if redo is not None and redo not in targets:
        targets.append(redo)                           # a redo re-frames even when nothing judged it weak

    before: dict[Key, tuple[bytes, str, str | None]] = {}
    redrawn: list[Key] = []
    down: list[Key] = []
    for n, shape in targets:
        label = _label(n, shape)
        before[(n, shape)] = (images.bytes[label], prints[label], plan.thumbnails[n - 1].frame_of(shape))
        if _reframe(project, backend, plan, images, prints, by_beat, (n, shape)):
            redrawn.append((n, shape))
        else:
            down.append((n, shape))
    result.reframed += len(redrawn)
    second = _judge(project, checker, plan, images, redrawn, result)

    for n, shape in dict.fromkeys(todo + targets):
        t = plan.thumbnails[n - 1]
        label = _label(n, shape)
        judged = {"checked": prints[label]} if checker is not None else {}
        if (n, shape) in down:
            why = first[label].reason if label in first and first[label].verdict == "weak" else ""
            t.set_state(shape, status="needs_you", reason=f"{why} — {COMFY_DOWN}" if why else COMFY_DOWN, **judged)
            continue
        verdict = second.get(label) if (n, shape) in redrawn else first.get(label)
        if verdict is None:                            # re-framed on request, nothing judged it
            t.set_state(shape, status="ok", reason="")
            continue
        if verdict.verdict == "weak" and label in first and first[label].verdict == "pass":
            # the original was better: keep its image and the frame it was drawn from
            images.bytes[label], prints[label], frame = before[(n, shape)]
            t.set_state(shape, frame=frame)
            verdict = first[label]
            result.notes.append(f"{shape} {n}: the re-frame looked worse — kept the original")
        status = "ok" if verdict.verdict == "pass" else "needs_you"
        t.set_state(shape, status=status, reason="" if status == "ok" else verdict.reason, checked=prints[label])


def _newer_than(path: Path, ref: Path) -> None:
    """Give `path` a later mtime than `ref` (even on a file system with coarse times)."""
    ref_ns, st = ref.stat().st_mtime_ns, path.stat()
    if st.st_mtime_ns <= ref_ns:
        os.utime(path, ns=(st.st_atime_ns, ref_ns + 1_000_000))


def _write(project: StoryProject, plan: PublishPlan, loaded_text: str, description: str, images: dict[str, bytes],
           notes: list[str]) -> None:
    """Write the kit aside and swap it in, saving the statuses to publish.yaml under its lock: as a whole when the
    file is as the build read it (then kit.md is the newer, so the kit reads as fresh), else merged into the edited
    file, which is written last so the kit reads as out of date."""
    final = project.export_dir / KIT_DIR
    tmp = project.export_dir / ".publish.tmp"
    path = publish_path(project)
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    try:
        atomic_write_text(tmp / "title.txt", plan.title + "\n")
        atomic_write_text(tmp / "tags.txt", tags_text(plan.tags) + "\n")
        atomic_write_text(tmp / "description.txt", description)
        names = []
        for label, data in images.items():
            name = f"{label}.jpg"
            (tmp / name).write_bytes(data)
            names.append(name)
        with file_lock(path):
            on_disk = path.read_text(encoding="utf-8") if path.is_file() else None
            edited = on_disk != loaded_text
            if not edited:
                atomic_write_text(path, _dump(plan))
            atomic_write_text(tmp / "kit.md", kit_markdown(plan, description, notes, sorted(names)))
            if final.exists():
                shutil.rmtree(final)
            tmp.rename(final)
            if edited and on_disk is not None:
                merged = merge_build_state(on_disk, plan)
                if merged is not None:
                    write_mapping(path, merged)
                _newer_than(path, final / "kit.md")
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
