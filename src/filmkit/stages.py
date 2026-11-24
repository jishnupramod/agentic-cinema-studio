"""The film pipeline as an ordered list of stages, each with a state and the command that moves it on.

Library only, and read-only: nothing here creates a file or folder. Several project helpers mkdir when they list
takes, so every listing is guarded by an existence check first. Both `acs film status` and the studio use this."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from .audio.approve import recommended_dialogue
from .audio.direct import attempts_for_line, dialogue_stale, line_status
from .audio.lines import LineProblem, shot_line
from .audio.voices import lines_by_speaker, list_auditions, load_voice, voice_ready
from .breakdown.run import read_script
from .director import attempts_for, recommended_approval
from .freshness import ShotFreshness, shot_freshness
from .models import Shot, Status
from .project import Project, ProjectError
from .sheets import all_subjects, list_records, read_approval, read_pick, subject_refs, uses
from .sound.plan import picks_path
from .sound.status import sound_summary

StageState = Literal["done", "ready", "needs_you", "blocked", "off"]


@dataclass
class Stage:
    id: str
    label: str
    state: StageState
    detail: str
    command: str | None      # exact CLI command (without -p) that moves it on; None when done/blocked/off/needs_you
    skipped: bool = False    # off only for now: work is waiting for something this Mac lacks (story sound)


@dataclass
class NextStep:
    stage: str | None        # None when every stage is done or off
    command: str | None
    why: str
    needs_you: bool


FILM_COMMANDS: tuple[str, ...] = (
    "acs film breakdown", "acs film sheets draw", "acs film voices draft", "acs film voices audition",
    "acs film dialogue", "acs film direct keyframes", "acs film direct videos", "acs film sound plan",
    "acs film sound make", "acs film preview", "acs film export",
)   # every command `stages` can emit — the studio maps each to a job


def _n(count: int, one: str, many: str | None = None) -> str:
    return f"{count} {one if count == 1 else (many or one + 's')}"


def _stage(sid: str, label: str, state: StageState, detail: str, command: str | None = None) -> Stage:
    return Stage(sid, label, state, detail, command if state == "ready" else None)


def _stale_tail(stale: int) -> str:
    return f" · {stale} stale" if stale else ""


# --- breakdown ---------------------------------------------------------------

def _breakdown(p: Project) -> Stage:
    if p.shots:
        return _stage("breakdown", "Breakdown", "done", _n(len(p.shots), "shot"))
    try:
        read_script(p.root)
    except ProjectError as e:
        return _stage("breakdown", "Breakdown", "blocked", str(e))
    return _stage("breakdown", "Breakdown", "ready", "no shots yet — break the script down", "acs film breakdown")


# --- sheets ------------------------------------------------------------------

def _sheets(p: Project) -> Stage:
    need_draw: list[str] = []
    need_approval: list[str] = []
    used = 0
    for subject in all_subjects(p):
        if not any(uses(s, subject) for s in p.shots):
            continue
        used += 1
        if read_approval(p, subject) is not None or subject_refs(p, subject):
            continue
        pick = read_pick(p, subject)
        if any(r.outcome == "ok" for r in list_records(p, subject)) or (pick is not None and pick.take_id):
            need_approval.append(subject.label)
        else:
            need_draw.append(subject.label)
    if need_draw:
        return _stage("sheets", "Reference sheets", "ready",
                      f"{_n(len(need_draw), 'subject')} without a sheet: {', '.join(need_draw)}",
                      "acs film sheets draw")
    if need_approval:
        return _stage("sheets", "Reference sheets", "needs_you",
                      f"approve sheets: {', '.join(need_approval)}")
    return _stage("sheets", "Reference sheets", "done", f"{_n(used, 'subject')} with a sheet or references")


# --- voices and dialogue -----------------------------------------------------

def _dialogue_shots(p: Project) -> list[Shot]:
    out = []
    for shot in p.shots:
        try:
            if shot_line(p, shot) is not None:
                out.append(shot)
        except LineProblem:
            continue
    return out


@dataclass
class VoiceGroups:
    """Every speaker with a line, and those whose voice is not ready by what it needs next (a ready voice is in none
    of the four lists)."""
    speakers: list[str]
    no_voice: list[str]          # no voice.yaml: `acs film voices draft`
    no_auditions: list[str]      # a design voice with no auditions: `acs film voices audition`
    waiting: list[str]           # auditions wait for you to approve one
    broken: list[str]            # "<cid>: <why>" (a clone voice that is not ready, an unreadable voice.yaml)


def voice_groups(p: Project) -> VoiceGroups:
    """Read-only. The Voices stage and `acs film voices draft/audition --pending` share this rule."""
    g = VoiceGroups(sorted(lines_by_speaker(p)), [], [], [], [])
    for cid in g.speakers:
        try:
            problem = voice_ready(p.root, cid)
            if problem is None:
                continue
            spec = load_voice(p.root, cid)
            auditions = list_auditions(p.root, cid) if spec is not None else []
        except (ProjectError, ValueError) as e:
            g.broken.append(f"{cid}: {e}")
            continue
        if spec is None:
            g.no_voice.append(cid)
        elif spec.source == "clone":
            g.broken.append(f"{cid}: {problem}")
        elif not auditions:
            g.no_auditions.append(cid)
        else:
            g.waiting.append(cid)
    return g


def _voices(p: Project) -> Stage:
    g = voice_groups(p)
    if not g.speakers:
        return _stage("voices", "Voices", "off", "no shot has dialogue")
    if g.no_voice:
        return _stage("voices", "Voices", "ready", f"no voice yet: {', '.join(g.no_voice)}", "acs film voices draft")
    if g.no_auditions:
        return _stage("voices", "Voices", "ready", f"no auditions yet: {', '.join(g.no_auditions)}",
                      "acs film voices audition")
    if g.broken:
        return _stage("voices", "Voices", "blocked", "; ".join(g.broken))
    if g.waiting:
        return _stage("voices", "Voices", "needs_you", f"approve an audition: {', '.join(g.waiting)}")
    return _stage("voices", "Voices", "done", f"{_n(len(g.speakers), 'voice')} ready")


def _dialogue(p: Project, voices: Stage) -> Stage:
    shots = _dialogue_shots(p)
    if not shots:
        return _stage("dialogue", "Dialogue", "off", "no shot has dialogue")
    if voices.state not in ("done", "off"):
        return _stage("dialogue", "Dialogue", "blocked", "waiting for voices")
    # A stale approval (made for another line text or voice) is work again, like an unapproved line.
    stale = {s.id for s in shots if s.approved.dialogue and dialogue_stale(p, s)}
    todo = [s for s in shots if not s.approved.dialogue or s.id in stale]
    if not todo:
        return _stage("dialogue", "Dialogue", "done", f"{len(shots)} of {len(shots)} lines approved")
    tail = _stale_tail(len(stale))
    no_takes: list[str] = []
    stuck: list[str] = []
    recommended = waiting = 0
    for shot in todo:
        status = line_status(p, shot)
        if status.reason is not None:
            stuck.append(f"{shot.id}: {status.reason}")
            continue
        if not (p.root / "takes" / shot.id / "dialogue").is_dir():
            no_takes.append(shot.id)
            continue
        if recommended_dialogue(p, shot):
            recommended += 1
            continue
        # Only takes made for the current line text and voice count, and an unchecked one is checked by
        # `acs film dialogue` first, so neither is waiting for you.
        attempts = attempts_for_line(p.root, shot.id, status.line, status.vhash,
                                     status.spec.engine or p.film.audio.engine)
        if any(t.outcome == "ok" and t.verdict is not None for t in attempts):
            waiting += 1
        else:
            no_takes.append(shot.id)
    approved = len(shots) - len(todo)
    if no_takes:
        return _stage("dialogue", "Dialogue", "ready",
                      f"{approved} of {len(shots)} lines approved · {_n(len(no_takes), 'line')} without takes"
                      + tail, "acs film dialogue")
    if recommended or waiting:
        return _stage("dialogue", "Dialogue", "needs_you",
                      f"{approved} of {len(shots)} lines approved · {recommended} recommended to approve"
                      + (f" · {waiting} to review" if waiting else "") + tail)
    return _stage("dialogue", "Dialogue", "blocked", "; ".join(stuck) + tail)


# --- keyframes and videos ----------------------------------------------------

def _next_kind(shot: Shot, fresh: ShotFreshness) -> str:
    """The kind `recommended_approval` looks at next: the keyframe until a fresh one is approved, then the video."""
    return "video" if shot.approved.keyframe and fresh.keyframe.state != "stale" else "keyframe"


def _recommended_count(p: Project, shots: list[Shot], fresh: dict[str, ShotFreshness]) -> int:
    n = 0
    for shot in shots:
        if not (p.root / "takes" / shot.id / _next_kind(shot, fresh[shot.id])).is_dir():
            continue
        if recommended_approval(p, shot) is not None:
            n += 1
    return n


def _has_candidates(p: Project, shot: Shot, kind: str) -> bool:
    """Whether the shot has fresh ok takes of `kind` to choose from. `attempts_for` lists through `take_dir`,
    which creates the folder, so a missing folder is checked first: it means no candidates."""
    if not (p.root / "takes" / shot.id / kind).is_dir():
        return False
    return bool(attempts_for(p, shot.id, kind))


def _split_stale(p: Project, stale: list[Shot], kind: str) -> tuple[list[Shot], list[Shot]]:
    """(stale shots with fresh candidates — waiting for you, stale shots without — work to run)."""
    waiting = [s for s in stale if _has_candidates(p, s, kind)]
    return waiting, [s for s in stale if all(w.id != s.id for w in waiting)]


def _takes_all_stale(p: Project, shot: Shot, kind: str) -> bool:
    """Whether the shot has ok takes of `kind` (a video's from the approved keyframe) and every one is stale.
    The folder is checked first: `list_takes` creates it."""
    if not (p.root / "takes" / shot.id / kind).is_dir():
        return False
    takes = [t for t in p.list_takes(shot.id, kind) if t.outcome == "ok"
             and (kind == "keyframe" or t.source_keyframe == shot.approved.keyframe)]
    return bool(takes) and not attempts_for(p, shot.id, kind)


def _split_review(p: Project, shots: list[Shot], kind: str) -> tuple[list[Shot], list[Shot]]:
    """Shots whose status says takes wait for you: (those still waiting for you, those whose takes all went stale
    since — an edit before any was approved — work to run)."""
    redo = [s for s in shots if _takes_all_stale(p, s, kind)]
    return [s for s in shots if all(r.id != s.id for r in redo)], redo


def _waits_for_previous_video(p: Project, shot: Shot, fresh: ShotFreshness) -> bool:
    """A chained shot that needs a keyframe while its previous shot has no approved video: there is nothing to
    chain from yet, so it is not Keyframes work. It waits on Videos (for the previous shot), then comes back."""
    if shot.start_from != "previous_shot" or (shot.approved.keyframe and fresh.keyframe.state != "stale"):
        return False
    prev = p.previous_shot(shot.id)
    if prev is None or prev.approved.video:
        return False
    return not _has_candidates(p, shot, "keyframe")


def _waiting_tail(waiting: int) -> str:
    return f" · {waiting} waiting for the previous shot's video" if waiting else ""


def _keyframes(p: Project, sheets: Stage) -> Stage:
    if sheets.state != "done":
        return _stage("keyframes", "Keyframes", "blocked", "waiting for reference sheets")
    fresh = {s.id: shot_freshness(p, s) for s in p.shots}
    waits = {s.id for s in p.shots if _waits_for_previous_video(p, s, fresh[s.id])}
    shots = [s for s in p.shots if s.id not in waits]
    stale = [s for s in shots if fresh[s.id].keyframe.state == "stale"]
    stale_review, stale_redo = _split_stale(p, stale, "keyframe")
    planned = [s for s in shots if s.status == Status.planned]
    status_review, status_redo = _split_review(p, [s for s in shots if s.status == Status.keyframe_ready
                                                   and fresh[s.id].keyframe.state != "stale"], "keyframe")
    review = status_review + stale_review
    total = len(p.shots)
    have = sum(bool(s.approved.keyframe) and fresh[s.id].keyframe.state != "stale" for s in p.shots)
    tail = _stale_tail(len(stale)) + _waiting_tail(len(waits))
    if planned or stale_redo or status_redo:
        detail = f"{_n(len(planned), 'shot')} planned" if planned else \
            f"{have} of {total} shots have an approved keyframe"
        return _stage("keyframes", "Keyframes", "ready", detail + tail, "acs film direct keyframes")
    if review:
        return _stage("keyframes", "Keyframes", "needs_you",
                      f"{_n(len(review), 'shot')} to approve · {_recommended_count(p, review, fresh)} recommended "
                      f"to approve" + tail)
    return _stage("keyframes", "Keyframes", "done", f"{have} of {total} shots have an approved keyframe" + tail)


def _videos(p: Project, keyframes: Stage) -> Stage:
    if keyframes.state != "done":
        return _stage("videos", "Videos", "blocked", "waiting for keyframes")
    fresh = {s.id: shot_freshness(p, s) for s in p.shots}
    # A shot whose approved keyframe is stale is not Videos work: it waits for the previous shot's video (see
    # `_waits_for_previous_video`), and is neither counted nor animated here until its keyframe is redone.
    shots = [s for s in p.shots if fresh[s.id].keyframe.state != "stale"]
    # The same rule as `direct videos`: a stale video counts once its approved keyframe is fresh.
    stale = [s for s in shots if s.approved.keyframe and fresh[s.id].video.state == "stale"]
    stale_review, stale_redo = _split_stale(p, stale, "video")
    total = len(p.shots)
    stale_ids = {s.id for s in stale}
    approved = sum(s.status == Status.approved and s.id not in stale_ids for s in shots)
    status_review, status_redo = _split_review(p, [s for s in shots if s.status == Status.video_ready
                                                   and s.id not in stale_ids], "video")
    ready = [s for s in shots if s.status == Status.keyframe_approved] + stale_redo + status_redo
    review = status_review + stale_review
    tail = _stale_tail(len(stale))
    if ready:
        return _stage("videos", "Videos", "ready",
                      f"{approved} of {total} shots approved · {len(ready)} to animate" + tail, "acs film direct videos")
    if review:
        return _stage("videos", "Videos", "needs_you",
                      f"{approved} of {total} shots approved · {_recommended_count(p, review, fresh)} recommended "
                      f"to approve" + tail)
    return _stage("videos", "Videos", "done", f"{approved} of {total} shots approved")


# --- sound -------------------------------------------------------------------

def _sound(p: Project, videos: Stage) -> Stage:
    if not p.film.sound.enabled:
        return _stage("sound", "Sound", "off", "sound is off")
    if videos.state != "done":
        return _stage("sound", "Sound", "blocked", "waiting for videos")
    s = sound_summary(p)
    if s.state == "broken":
        return _stage("sound", "Sound", "blocked", s.next)
    if s.state == "absent":
        return _stage("sound", "Sound", "ready", "No sound plan yet", "acs film sound plan")
    detail = f"{_n(s.ready, 'cue')} ready"
    if s.needs_takes:
        detail += f" · {s.needs_takes} need takes"
    if s.unwatched:
        detail += f" · {_n(len(s.unwatched), 'shot')} not yet watched"
    if s.next in ("acs film sound plan", "acs film sound make"):
        return _stage("sound", "Sound", "ready", detail, s.next)
    if s.needs_you:
        return _stage("sound", "Sound", "needs_you", f"{detail} · {s.needs_you} need you")
    return _stage("sound", "Sound", "done", detail)


# --- preview and export ------------------------------------------------------

def _newest_approval_mtime(project: Project) -> float:
    """The newest mtime among every approved take's sidecar JSON, sound/picks.yaml and shots.yaml (0.0 when none exist)."""
    newest = 0.0
    for shot in project.shots:
        for kind, take_id in (("keyframe", shot.approved.keyframe), ("video", shot.approved.video),
                              ("dialogue", shot.approved.dialogue)):
            if take_id:
                sidecar = project.root / "takes" / shot.id / kind / f"{take_id}.json"
                if sidecar.is_file():
                    newest = max(newest, sidecar.stat().st_mtime)
    # shots.yaml changes on every approval, including re-approving a take whose own sidecar is old.
    for extra in (picks_path(project), project.root / "shots.yaml"):
        if extra.is_file():
            newest = max(newest, extra.stat().st_mtime)
    return newest


def _output(p: Project, videos: Stage, sid: str, label: str, rel: str, command: str) -> Stage:
    if videos.state != "done":
        return _stage(sid, label, "blocked", "waiting for videos")
    path = p.root / rel
    if path.is_file() and path.stat().st_mtime >= _newest_approval_mtime(p):
        return _stage(sid, label, "done", f"{label} is up to date")
    detail = f"{label} is out of date" if path.is_file() else f"No {label.lower()} yet"
    return _stage(sid, label, "ready", detail, command)


# --- the pipeline ------------------------------------------------------------

def stages(project: Project) -> list[Stage]:
    breakdown = _breakdown(project)
    sheets = _sheets(project)
    voices = _voices(project)
    dialogue = _dialogue(project, voices)
    keyframes = _keyframes(project, sheets)
    videos = _videos(project, keyframes)
    sound = _sound(project, videos)
    preview = _output(project, videos, "preview", "Preview", "export/preview.mp4", "acs film preview")
    export = _output(project, videos, "export", "Export", "export/timeline.fcpxml", "acs film export")
    return [breakdown, sheets, voices, dialogue, keyframes, videos, sound, preview, export]


def next_step(project: Project) -> NextStep:
    for st in stages(project):
        if st.state in ("done", "off"):
            continue
        if st.state == "ready":
            return NextStep(st.id, st.command, st.detail, False)
        if st.state == "needs_you":
            return NextStep(st.id, None, st.detail, True)
        # blocked: an earlier stage it waits on is never done-or-off here (it would have been picked first),
        # so a blocked stage reached is blocked on itself (no script.md, a broken sound.yaml): nothing to run.
        return NextStep(st.id, None, st.detail, False)
    return NextStep(None, None, "all done", False)
