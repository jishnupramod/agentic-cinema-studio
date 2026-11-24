"""Approving a dialogue take. Voices are recorded before videos, so approving a take sets
its shot's duration to the spoken length (clamped to the shot's usual bounds) as long as the
shot has no real video yet (an `ok` video take; a failed attempt doesn't count) — once it
does, the shot's length is not moved to fit a line recorded after the fact. A take whose
length was never measured leaves the shot's length alone. Approval never changes
`Shot.status` or the keyframe/video approval chain; that stays exactly as `state.approve`
leaves it.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from ..models import Film, Shot
from ..project import Project, ProjectError
from .direct import attempts_for_line, dialogue_stale, line_status, recommend_line
from .lines import LineProblem, shot_line
from .takes import read_dialogue_take
from .voices import voice_hash

TAKE_LENGTH_UNKNOWN = "take length unknown — shot length unchanged"
# How far past the shot a line must run before it counts: rounding up to the frame grid can
# leave the shot a hair short of the spoken length in floating point.
_OVERRUN_EPSILON_S = 1e-6


def shot_duration_for(take_duration: float, film: Film) -> float:
    """Round `take_duration + tail_s` up to the film's frame grid (1/fps), then clamp to
    `[min_shot_s, max_shot_s]`. The epsilon subtracted before rounding keeps a duration that
    already lands exactly on a frame boundary (e.g. 32.0 s at 16 fps) from being pushed to the
    next frame by floating-point error."""
    frames = math.ceil((take_duration + film.audio.tail_s) * film.fps - 1e-9)
    seconds = frames / film.fps
    return min(max(seconds, film.breakdown.min_shot_s), film.breakdown.max_shot_s)


def has_video(project: Project, shot_id: str) -> bool:
    """Whether the shot has a real video: a video take that came out `ok`. A failed attempt
    left nothing to fit a line to, so it doesn't freeze the shot's length."""
    return any(t.outcome == "ok" for t in project.list_takes(shot_id, "video"))


@dataclass(frozen=True)
class ApprovalEffect:
    """What approving a dialogue take does to its shot's length -- shared by `approve_dialogue`
    and the dialogue report, so what the report promises is what approving does."""
    duration: float | None      # the shot's new length, or None when approving leaves it alone
    overrun: float | None       # how far the spoken line (plus tail) runs past the shot, if it does
    length_known: bool          # False when the take's length was never measured


def approval_effect(project: Project, shot: Shot, take_duration: float | None) -> ApprovalEffect:
    """The effect of approving a take `take_duration` seconds long for `shot`: no video yet ->
    the shot is sized to the line (clamped); a video exists -> its length stays. Either way the
    line may still run past the shot (a line longer than a clip, or one recorded after the
    video), which `overrun` reports. An unknown take length changes nothing."""
    if take_duration is None:
        return ApprovalEffect(None, None, False)
    new_duration = None if has_video(project, shot.id) else shot_duration_for(take_duration, project.film)
    length = shot.duration if new_duration is None else new_duration
    overrun = take_duration + project.film.audio.tail_s - length
    return ApprovalEffect(new_duration, overrun if overrun > _OVERRUN_EPSILON_S else None, True)


def approve_dialogue(project: Project, shot_id: str, take_id: str) -> tuple[float | None, str | None]:
    """Approve a dialogue take for a shot: `(new duration or None, warning or None)`.

    The take must exist, be `ok`, and have been checked (`verdict` set — a failed take may
    still be approved by hand). It must also match the shot's current line: the same spoken
    text and the same voice (a changed `reference.wav` or a rewritten line invalidates old
    takes). Sets `approved.dialogue`. If the shot has no real video yet, the shot's duration
    is set to the take's spoken length (clamped) and returned; otherwise the duration is left
    alone. A warning is returned when the line runs past the shot either way, or when the
    take's length is unknown (the duration is then left alone). `Shot.status` is never
    touched here."""
    shot = project.shot(shot_id)
    take = read_dialogue_take(project.root, shot_id, take_id)
    if take.outcome != "ok":
        raise ProjectError(f"shot {shot_id}: dialogue take '{take_id}' failed and has no audio")
    if take.verdict is None:
        raise ProjectError(f"shot {shot_id}: dialogue take '{take_id}' has not been checked yet")

    try:
        line = shot_line(project, shot)
    except LineProblem as e:
        raise ProjectError(f"shot {shot_id}: {e.message}") from e
    if line is None:
        raise ProjectError(f"shot {shot_id}: has no dialogue line")

    if take.text != line.text:
        raise ProjectError(
            f"shot {shot_id}: dialogue text has changed since take '{take_id}' was recorded")
    vhash = voice_hash(project.root, line.speaker_id)
    if take.voice_hash != vhash:
        raise ProjectError(
            f"shot {shot_id}: voice for '{line.speaker_id}' has changed since take '{take_id}' was recorded")

    effect: ApprovalEffect | None = None

    def fn(s: Shot) -> None:
        nonlocal effect
        effect = approval_effect(project, s, take.duration)
        s.approved.dialogue = take_id
        if effect.duration is not None:
            s.duration = effect.duration

    project.update_shot(shot_id, fn)

    if not effect.length_known:
        return None, TAKE_LENGTH_UNKNOWN
    warning = f"line runs past the shot by {effect.overrun:.2f} s" if effect.overrun is not None else None
    return effect.duration, warning


def recommended_dialogue(project: Project, shot: Shot) -> str | None:
    """The take id `approve --recommended` should approve for `shot`'s dialogue, or None:
    the shot needs no dialogue approved yet or its approved take is stale, a line the dialogue
    loop would record (the same `line_status` the loop and the report use: parseable, a ready
    voice with a reference, a readable voice.yaml) and a passing take."""
    if shot.approved.dialogue and not dialogue_stale(project, shot):
        return None
    status = line_status(project, shot)
    if status.reason is not None:
        return None
    attempts = attempts_for_line(project.root, shot.id, status.line, status.vhash,
                                 status.spec.engine or project.film.audio.engine)
    take_id, flag, _ = recommend_line(attempts)
    return take_id if flag == "pass" else None
