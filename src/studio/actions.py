"""Quick actions: approve or pick a take through the libraries' own calls, then return the refreshed view.

Every action first checks that its target exists (unknown -> NotFound -> 404), calls the library on a writable
project, and builds the returned detail from a fresh read-only load so it reflects the disk after the write.
A library refusal becomes `Refused` (-> 409); `can_force` is true only where the refusal was a failed check on a
take that exists, which `force=True` overrides."""
from __future__ import annotations

from typing import Callable

from filmkit import sheets as fsheets
from filmkit.audio import voices as fvoices
from filmkit.audio.approve import approve_dialogue
from filmkit.project import ProjectError
from filmkit.sound import takes as fsound
from filmkit.state import approve as approve_take
from storykit import cast as scast
from storykit import images as simages
from storykit import voice as svoice
from storykit.music import takes as smusic
from storykit.project import StoryError
from storykit.sound import takes as ssound

from .projects import NotFound, ProjectRef, load_film, load_film_readonly, load_story
from .views import cast as vcast
from .views import film as vfilm
from .views import sound as vsound
from .views import story as vstory

_REFUSALS = (ProjectError, StoryError, ValueError)


class Refused(Exception):
    """A library refused the action: reported as HTTP 409 with `can_force` telling the UI whether to offer
    'Approve anyway'."""

    def __init__(self, message: str, can_force: bool = False):
        super().__init__(message)
        self.can_force = can_force


def _call(fn: Callable, *args, can_force: Callable[[], bool] | None = None, **kw):
    try:
        return fn(*args, **kw)
    except _REFUSALS as e:
        # only a ValueError is the libraries' "failed its check" refusal; missing/failed takes raise the others
        raise Refused(str(e), isinstance(e, ValueError) and bool(can_force and can_force())) from e


# --- film ------------------------------------------------------------------------------------------------------

def film_approve(ref: ProjectRef, kind: str, shot_id: str, take_id: str, force: bool = False) -> dict:
    vfilm.shot_detail(ref, load_film_readonly(ref), shot_id)             # unknown shot -> NotFound
    project, notes = load_film(ref), []
    if kind == "dialogue":
        duration, warning = _call(approve_dialogue, project, shot_id, take_id)
        if duration is not None:
            notes.append(f"shot duration set to {duration:g} s")
        if warning:
            notes.append(warning)
    else:
        _call(approve_take, project, shot_id, take_id)
    return {"detail": vfilm.shot_detail(ref, load_film_readonly(ref), shot_id), "notes": notes}


def film_sheet(ref: ProjectRef, token: str, take_id: str) -> dict:
    vcast.film_cast_detail(ref, load_film_readonly(ref), token)           # unknown token -> NotFound
    approval = _call(fsheets.approve_sheet, load_film(ref), token, take_id)
    notes = list(approval.stale)                      # the library words each stale shot already
    return {"detail": vcast.film_cast_detail(ref, load_film_readonly(ref), token), "notes": notes}


def _audition_can_force(lister: Callable[[], list], audition_id: str, force: bool) -> Callable[[], bool]:
    def check() -> bool:
        rec = next((r for r in lister() if r.audition_id == audition_id), None)
        return rec is not None and rec.verdict == "fail" and not force
    return check


def film_voice(ref: ProjectRef, token: str, audition_id: str, force: bool = False) -> dict:
    detail = vcast.film_cast_detail(ref, load_film_readonly(ref), token)  # unknown token -> NotFound
    cid = detail.id
    _call(fvoices.approve_audition, load_film(ref).root, cid, audition_id, force=force,
          can_force=_audition_can_force(lambda: fvoices.list_auditions(ref.path, cid), audition_id, force))
    return {"detail": vcast.film_cast_detail(ref, load_film_readonly(ref), token), "notes": []}


def _sound_can_force(listing: Callable[[], list], take_id: str, force: bool) -> Callable[[], bool]:
    def check() -> bool:
        t = next((t for t in listing() if t.take_id == take_id), None)
        return t is not None and not force
    return check


def film_sound_pick(ref: ProjectRef, cue_id: str, take_id: str, force: bool = False) -> dict:
    vsound.film_sound_cue(ref, load_film_readonly(ref), cue_id)           # unknown cue -> NotFound
    project = load_film(ref)
    _call(fsound.approve_sound, project, cue_id, take_id, force=force,
          can_force=_sound_can_force(lambda: fsound.takes_of(project, cue_id), take_id, force))
    return {"detail": vsound.film_sound_cue(ref, load_film_readonly(ref), cue_id), "notes": []}


# --- story -----------------------------------------------------------------------------------------------------

def story_pick(ref: ProjectRef, what: str, beat_id: str, take_id: str, line: int | None) -> dict:
    vstory.beat_detail(ref, load_story(ref), beat_id)                     # unknown beat -> NotFound
    project = load_story(ref)
    if what == "image":
        _call(simages.pick_image, project, beat_id, take_id)
    elif line is None:
        raise Refused("a line number is required to pick a line take")
    else:
        _call(svoice.pick_line, project, beat_id, line, take_id)
    return {"detail": vstory.beat_detail(ref, load_story(ref), beat_id)}


def story_sheet(ref: ProjectRef, cid: str, take_id: str) -> dict:
    vcast.story_cast_detail(ref, load_story(ref), cid)                    # unknown cast -> NotFound
    _call(scast.approve_sheet, load_story(ref), cid, take_id)
    return {"detail": vcast.story_cast_detail(ref, load_story(ref), cid), "notes": []}


def story_voice(ref: ProjectRef, cid: str, audition_id: str, force: bool = False) -> dict:
    detail = vcast.story_cast_detail(ref, load_story(ref), cid)           # unknown cast -> NotFound
    project = load_story(ref)
    if detail.kind == "place":
        raise Refused(f"'{cid}' is not a character or the narrator in this story")
    vdir = project.voice_dir(cid)
    _call(fvoices.approve_audition_at, vdir, cid, audition_id, force=force, hints=scast.STORY_HINTS,
          can_force=_audition_can_force(lambda: fvoices.list_auditions_at(vdir), audition_id, force))
    return {"detail": vcast.story_cast_detail(ref, load_story(ref), cid), "notes": []}


def story_music_pick(ref: ProjectRef, cue_id: str, take_id: str, force: bool = False) -> dict:
    vsound.story_music_cue(ref, load_story(ref), cue_id)                  # unknown cue -> NotFound
    project = load_story(ref)
    _call(smusic.approve_music, project, cue_id, take_id, force=force,
          can_force=_sound_can_force(lambda: smusic._takes(project, cue_id), take_id, force))
    return {"detail": vsound.story_music_cue(ref, load_story(ref), cue_id), "notes": []}


def story_sound_pick(ref: ProjectRef, cue_id: str, take_id: str, force: bool = False) -> dict:
    vsound.story_sound_cue(ref, load_story(ref), cue_id)                  # unknown cue -> NotFound
    project = load_story(ref)
    _call(ssound.approve_sound, project, cue_id, take_id, force=force,
          can_force=_sound_can_force(lambda: ssound._takes(project, cue_id), take_id, force))
    return {"detail": vsound.story_sound_cue(ref, load_story(ref), cue_id), "notes": []}
