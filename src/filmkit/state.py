from __future__ import annotations

from .models import Status
from .project import Project, ProjectError


def mark_keyframe_ready(project: Project, shot_id: str) -> None:
    def fn(shot):
        if shot.status is Status.planned:
            shot.status = Status.keyframe_ready
    project.update_shot(shot_id, fn)


def mark_video_ready(project: Project, shot_id: str) -> None:
    def fn(shot):
        if shot.status is Status.keyframe_approved:
            shot.status = Status.video_ready
    project.update_shot(shot_id, fn)


def approve(project: Project, shot_id: str, take_id: str) -> None:
    project.shot(shot_id)                          # raises "unknown shot" early
    rec = project.read_take(shot_id, take_id)      # raises "has no take"
    media = project.take_file(shot_id, take_id)    # raises "failed take"
    if not media.exists():
        raise ProjectError(f"shot {shot_id}: take {take_id} media file is missing ({media})")

    def fn(shot):
        if rec.kind == "keyframe":
            if shot.approved.keyframe != take_id:
                shot.approved.keyframe = take_id
                shot.approved.video = None
                shot.status = Status.keyframe_approved
            elif shot.status in (Status.planned, Status.keyframe_ready):
                shot.status = Status.keyframe_approved
        else:
            if not shot.approved.keyframe:
                raise ProjectError(f"shot {shot_id}: approve a keyframe first")
            if rec.source_keyframe != shot.approved.keyframe:
                raise ProjectError(
                    f"shot {shot_id}: take {take_id} was made from keyframe {rec.source_keyframe}, "
                    f"but the approved keyframe is {shot.approved.keyframe}")
            shot.approved.video = take_id
            shot.status = Status.approved

            # Apply overrides for video takes
            if rec.overrides is not None:
                if rec.overrides.duration is not None:
                    shot.duration = rec.overrides.duration
                if rec.overrides.end_frame is not None and shot.end_frame is None:
                    shot.end_frame = rec.overrides.end_frame

    project.update_shot(shot_id, fn)
