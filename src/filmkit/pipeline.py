from __future__ import annotations

import random
import shutil
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone

from .backends import Backend, BackendError, ImageJob, TemplateInfo, VideoJob, snap_frames
from .freshness import chained_basis, keyframe_basis, video_basis
from .media import MediaError, extract_last_frame
from .models import Shot, Status, TakeOverrides, TakeRecord
from .project import Project, ProjectError
from .prompts import keyframe_prompt, motion_prompt, select_refs
from .state import mark_keyframe_ready, mark_video_ready


class ProjectInvalid(Exception):
    def __init__(self, problems: list[str]):
        super().__init__("project is invalid:\n" + "\n".join(f"  - {p}" for p in problems))
        self.problems = problems


class PreflightError(Exception):
    def __init__(self, problems: list[str]):
        super().__init__("backend is not ready:\n" + "\n".join(f"  - {p}" for p in problems))
        self.problems = problems


@dataclass
class RunSummary:
    done: list[str] = field(default_factory=list)
    failed: list[tuple[str, str]] = field(default_factory=list)
    skipped: list[tuple[str, str]] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.failed


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _preflight(project: Project, backend: Backend, templates: list[str]) -> None:
    problems = project.validate()
    if problems:
        raise ProjectInvalid(problems)
    issues = backend.check(templates)
    if issues:
        raise PreflightError([i.message for i in issues])


def _targets(project: Project, shot_ids: list[str] | None, status: Status) -> list[Shot]:
    if shot_ids:
        return [project.shot(i) for i in shot_ids]
    return [s for s in project.shots if s.status is status]


def _seed(seed: int | None, i: int) -> int:
    return seed + i if seed is not None else random.randrange(2**32)


def chain_keyframe_take(project: Project, shot_id: str, log=print) -> TakeRecord | None:
    """Copy the previous shot's approved video's last frame in as this shot's keyframe.
    Returns None when the previous shot has no approved video (caller reports "skipped")."""
    shot = project.shot(shot_id)
    prev = project.previous_shot(shot.id)
    if prev is None or not prev.approved.video:
        return None
    take_id = project.next_take_id(shot.id, "keyframe")
    src = project.last_frame(prev.id, prev.approved.video)
    rec = TakeRecord(take_id=take_id, shot_id=shot.id, outcome="ok", source="chained",
                     file=f"{take_id}.png", backend="chain", created=_now(),
                     refs=[str(src.relative_to(project.root))],
                     basis=chained_basis(prev.id, prev.approved.video))
    if not src.exists():
        rec.outcome, rec.file, rec.error = "failed", None, f"missing last frame {src}"
        project.write_take(rec)
        return rec
    shutil.copyfile(src, project.take_dir(shot.id, "keyframe") / rec.file)
    project.write_take(rec)
    mark_keyframe_ready(project, shot.id)
    log(f"{shot.id}: chained keyframe {take_id} from {prev.id}")
    return rec


def prepare_keyframes(project: Project, backend: Backend) -> TemplateInfo:
    """Today's keyframe pre-flight: validate the project, check the backend, confirm the
    keyframe_template is an image template."""
    template = project.film.keyframe_template
    _preflight(project, backend, [template])
    info = backend.template_info(template)
    if info.kind != "image":
        raise PreflightError([f"keyframe_template '{template}' is kind '{info.kind}', expected 'image'"])
    return info


def generate_keyframe_take(project: Project, backend: Backend, shot_id: str, *, info: TemplateInfo,
                            seed: int, overrides: TakeOverrides | None = None,
                            revision_of: str | None = None, rationale: str | None = None,
                            log=print) -> TakeRecord:
    """Generate one keyframe take for a non-chained shot. Never raises for generation
    failures: the returned record's outcome is "failed" instead. overrides.duration and
    overrides.end_frame don't apply to keyframes but are still recorded on the take."""
    shot = project.shot(shot_id)
    template = project.film.keyframe_template
    width, height = project.film.keyframe_size()
    refs = select_refs(project, shot, info.max_refs)
    take_id = project.next_take_id(shot.id, "keyframe")
    text = overrides.prompt if overrides else None
    job = ImageJob(prompt=keyframe_prompt(project, shot, text), negative=project.style.negative,
                   seed=seed, width=width, height=height, refs=refs,
                   template=template, out_dir=project.take_dir(shot.id, "keyframe"), stem=take_id)
    rec = TakeRecord(take_id=take_id, shot_id=shot.id, outcome="ok", prompt=job.prompt,
                     negative=job.negative, seed=job.seed, template=template, models=info.models,
                     refs=[str(r.relative_to(project.root)) for r in refs],
                     width=width, height=height, backend=backend.name, created=_now(),
                     overrides=overrides, revision_of=revision_of, rationale=rationale,
                     basis=keyframe_basis(project, shot, refs))
    log(f"{shot.id}: generating keyframe {take_id} …")
    t0 = time.monotonic()
    try:
        files = backend.generate_image(job)
        rec.file = files[0].name
    except BackendError as e:
        rec.outcome, rec.error = "failed", str(e)
    except Exception as e:   # unattended batches must survive any single take blowing up
        rec.outcome, rec.error = "failed", f"{type(e).__name__}: {e}"
    rec.elapsed_s = round(time.monotonic() - t0, 1)
    project.write_take(rec)
    if rec.outcome == "ok":
        mark_keyframe_ready(project, shot.id)
    else:
        log(f"{shot.id}: FAILED {take_id}: {rec.error}")
    return rec


def run_keyframes(project, backend, shot_ids=None, takes=1, seed=None, log=print) -> RunSummary:
    info = prepare_keyframes(project, backend)
    summary = RunSummary()
    for shot in _targets(project, shot_ids, Status.planned):
        if shot.backend != "local":
            summary.skipped.append((shot.id, f"backend '{shot.backend}' is not available"))
            continue
        if shot.start_from == "previous_shot":
            rec = chain_keyframe_take(project, shot.id, log=log)
            if rec is None:
                prev = project.previous_shot(shot.id)
                name = prev.id if prev else "(none)"
                summary.skipped.append((shot.id, f"previous shot {name} has no approved video"))
            elif rec.outcome == "ok":
                summary.done.append(f"{shot.id}/{rec.take_id}")
            else:
                summary.failed.append((shot.id, rec.error))
            continue
        for i in range(takes):
            rec = generate_keyframe_take(project, backend, shot.id, info=info, seed=_seed(seed, i), log=log)
            if rec.outcome == "ok":
                summary.done.append(f"{shot.id}/{rec.take_id}")
            else:
                summary.failed.append((shot.id, rec.error))
    return summary


def _check_video_template(name: str, label: str, info) -> list[str]:
    if info.kind != "video":
        return [f"{label} '{name}' is kind '{info.kind}', expected 'video'"]
    if not info.has_start_image:
        return [f"{label} '{name}' has no start_image slot; it cannot animate an approved keyframe"]
    return []


@dataclass
class VideoTemplates:
    infos: dict[str, TemplateInfo]

    @classmethod
    def prepare(cls, project: Project, backend: Backend, need_plain: bool,
                need_end_frame: bool) -> "VideoTemplates":
        """Today's video pre-flight: validate the project, check the backend on exactly the
        needed templates, and confirm each is usable (kind, start_image, end_image slots)."""
        film = project.film
        templates = [t for t, needed in ((film.video_template, need_plain),
                                         (film.end_frame_template, need_end_frame)) if needed]
        _preflight(project, backend, templates)

        infos: dict[str, TemplateInfo] = {}
        problems: list[str] = []
        if need_plain:
            infos[film.video_template] = backend.template_info(film.video_template)
            problems += _check_video_template(film.video_template, "video_template", infos[film.video_template])
        if need_end_frame:
            info = backend.template_info(film.end_frame_template)
            infos[film.end_frame_template] = info
            problems += _check_video_template(film.end_frame_template, "end_frame_template", info)
            if not info.has_end_image:
                problems.append(f"template '{film.end_frame_template}' cannot be used for end_frame "
                                "shots: it has no end_image slot")
        if problems:
            raise PreflightError(problems)
        return cls(infos=infos)


def generate_video_take(project: Project, backend: Backend, shot_id: str, *, templates: VideoTemplates,
                         seed: int, overrides: TakeOverrides | None = None,
                         revision_of: str | None = None, rationale: str | None = None,
                         log_frames: bool = True, log=print) -> TakeRecord:
    """Generate one video take. Effective duration/end_frame apply overrides, with an existing
    shot end_frame always winning. Requires an approved keyframe (raises ProjectError otherwise;
    callers check shot.approved.keyframe first). Never raises for generation failures: the
    returned record's outcome is "failed" instead.

    log_frames controls the "requested N frames, using M" line: the frame count is the same
    for every take of a shot, so a caller generating several takes should only log it once
    (log_frames=False for the rest) instead of once per take."""
    film = project.film
    shot = project.shot(shot_id)
    if not shot.approved.keyframe:
        raise ProjectError(f"shot {shot.id} has no approved keyframe")

    duration = (overrides.duration if overrides else None) or shot.duration
    end_frame = shot.end_frame or (overrides.end_frame if overrides else None)
    template = film.end_frame_template if end_frame else film.video_template
    info = templates.infos[template]

    start = project.take_file(shot.id, shot.approved.keyframe)
    if end_frame == "hold":
        end_keyframe = shot.approved.keyframe
        end_image = start
        end_note = f", end frame: hold={end_keyframe}"
    elif end_frame:
        end_keyframe = end_frame
        end_image = project.take_file(shot.id, end_keyframe)
        end_note = f", end frame: {end_keyframe}"
    else:
        end_keyframe, end_image, end_note = None, None, ""

    requested = round(duration * film.fps)
    frames = snap_frames(requested, info)
    if frames != requested and log_frames:
        log(f"{shot.id}: requested {requested} frames, using {frames} "
            f"(template allows multiples of {info.frame_multiple} + {info.frame_offset}, "
            f"up to {info.max_frames})")

    take_id = project.next_take_id(shot.id, "video")
    text = overrides.prompt if overrides else None
    job = VideoJob(prompt=motion_prompt(project, shot, text), negative=project.style.negative,
                   seed=seed, width=film.width, height=film.height, frames=frames,
                   fps=film.fps, start_image=start, template=template,
                   out_dir=project.take_dir(shot.id, "video"), stem=take_id, end_image=end_image)
    rec = TakeRecord(take_id=take_id, shot_id=shot.id, outcome="ok", prompt=job.prompt,
                     negative=job.negative, seed=job.seed, template=template, models=info.models,
                     refs=[str(start.relative_to(project.root))], width=film.width,
                     height=film.height, frames=frames, fps=film.fps, backend=backend.name,
                     source_keyframe=shot.approved.keyframe, end_keyframe=end_keyframe, created=_now(),
                     overrides=overrides, revision_of=revision_of, rationale=rationale,
                     basis=video_basis(project, shot, duration, shot.approved.keyframe))
    log(f"{shot.id}: generating video {take_id} ({frames} frames{end_note}) …")
    t0 = time.monotonic()
    try:
        files = backend.generate_video(job)
        rec.file = files[0].name
        extract_last_frame(files[0], project.last_frame(shot.id, take_id))
    except (BackendError, MediaError) as e:
        rec.outcome, rec.file, rec.error = "failed", None, str(e)
    except Exception as e:   # unattended batches must survive any single take blowing up
        rec.outcome, rec.file, rec.error = "failed", None, f"{type(e).__name__}: {e}"
    rec.elapsed_s = round(time.monotonic() - t0, 1)
    project.write_take(rec)
    if rec.outcome == "ok":
        mark_video_ready(project, shot.id)
    else:
        log(f"{shot.id}: FAILED {take_id}: {rec.error}")
    return rec


def run_videos(project, backend, shot_ids=None, takes=1, seed=None, log=print) -> RunSummary:
    targets = _targets(project, shot_ids, Status.keyframe_approved)
    need_plain = any(not s.end_frame for s in targets)
    need_end_frame = any(s.end_frame for s in targets)
    templates = VideoTemplates.prepare(project, backend, need_plain, need_end_frame)

    summary = RunSummary()
    for shot in targets:
        if shot.backend != "local":
            summary.skipped.append((shot.id, f"backend '{shot.backend}' is not available"))
            continue
        if not shot.approved.keyframe:
            summary.skipped.append((shot.id, "no approved keyframe"))
            continue
        for i in range(takes):
            rec = generate_video_take(project, backend, shot.id, templates=templates,
                                      seed=_seed(seed, i), log_frames=(i == 0), log=log)
            if rec.outcome == "ok":
                summary.done.append(f"{shot.id}/{rec.take_id}")
            else:
                summary.failed.append((shot.id, rec.error))
    return summary
