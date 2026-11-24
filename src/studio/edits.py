"""In-place edits: check the target exists (unknown -> NotFound -> 404), call the library on a freshly loaded
writable project, and answer with the refreshed read-only detail plus the library's EditResult."""
from __future__ import annotations

from filmkit import edit as fedit
from filmkit import sheets as fsheets
from storykit import edit as sedit

from .projects import ProjectRef, load_film, load_film_readonly, load_story
from .views import cast as vcast
from .views import edit_fields as vfields
from .views import film as vfilm
from .views import sound as vsound
from .views import story as vstory


def _running_note(target: str, running: set[str], ids: set[str] | None = None) -> list[str]:
    """The note when a running job targets the edited item (`ids`: every id a job may name it by)."""
    if (ids or {target}) & running:
        return [f"a job is working on {target}; anything it makes from the old values will show as stale"]
    return []


def _answer(detail, result, notes: list[str]) -> dict:
    return {"detail": detail, "changed": result.changed, "effects": result.effects, "notes": notes}


def film_shot(ref: ProjectRef, shot_id: str, set_: dict, expect: dict, running: set[str]) -> dict:
    vfilm.shot_detail(ref, load_film_readonly(ref), shot_id)              # unknown shot -> NotFound
    result = fedit.edit_shot(load_film(ref), shot_id, set_, expect)
    return _answer(vfilm.shot_detail(ref, load_film_readonly(ref), shot_id), result,
                   result.notes + _running_note(shot_id, running))


def film_cast(ref: ProjectRef, token: str, set_: dict, expect: dict, running: set[str]) -> dict:
    readonly = load_film_readonly(ref)
    subject = vcast._film_subject(readonly, token)                        # unknown token -> NotFound
    # Sheet jobs target the Cast token ("kind:id" when a character and a location share an id), voice jobs the
    # character id.
    targets = {token, subject.token, fsheets.cli_arg(readonly, subject)}
    if subject.kind == "character":
        targets.add(subject.id)
    project = load_film(ref)
    edit = fedit.edit_character if subject.kind == "character" else fedit.edit_location
    result = edit(project, subject.id, set_, expect)
    return _answer(vcast.film_cast_detail(ref, load_film_readonly(ref), token), result,
                   result.notes + _running_note(token, running, targets))


def film_style(ref: ProjectRef, set_: dict, expect: dict) -> dict:
    result = fedit.edit_style(load_film(ref), set_, expect)
    return _answer(style_detail(ref), result, result.notes)


def style_detail(ref: ProjectRef) -> vfields.StyleDetail:
    return vfields.StyleDetail(edit=vfields.style_fields(load_film_readonly(ref)))


def film_sound(ref: ProjectRef, cue_id: str, set_: dict, expect: dict, running: set[str]) -> dict:
    project = load_film_readonly(ref)
    plan, _ = vsound._film_plan(project)
    if plan is not None or not (ref.path / "sound.yaml").is_file():
        vsound.film_sound_cue(ref, project, cue_id)                       # unknown cue -> NotFound
    # a plan that does not parse is left to the library, which answers "fix sound.yaml first"
    result = fedit.edit_sound_cue(load_film(ref), cue_id, set_, expect)
    detail = vsound.film_sound_cue(ref, load_film_readonly(ref), cue_id)
    detail.row.running = cue_id in running
    return _answer(detail, result, result.notes + _running_note(cue_id, running))


# --- stories -------------------------------------------------------------------------------------------------

def story_beat(ref: ProjectRef, beat_id: str, set_: dict, expect: dict, running: set[str]) -> dict:
    vstory.beat_detail(ref, load_story(ref), beat_id)                     # unknown beat -> NotFound
    result = sedit.edit_beat(load_story(ref), beat_id, set_, expect)
    return _answer(vstory.beat_detail(ref, load_story(ref), beat_id), result,
                   result.notes + _running_note(beat_id, running))


def story_cast(ref: ProjectRef, cid: str, set_: dict, expect: dict, running: set[str]) -> dict:
    vcast._entry(load_story(ref), cid)                                    # only a listed id reaches the path
    result = sedit.edit_cast(load_story(ref), cid, set_, expect)
    return _answer(vcast.story_cast_detail(ref, load_story(ref), cid), result,
                   result.notes + _running_note(cid, running))


def story_settings(ref: ProjectRef, set_: dict, expect: dict) -> dict:
    result = sedit.edit_settings(load_story(ref), set_, expect)
    return _answer(settings_detail(ref), result, result.notes)


def settings_detail(ref: ProjectRef) -> vfields.SettingsDetail:
    return vfields.SettingsDetail(edit=vfields.settings_fields(load_story(ref)))


def story_music(ref: ProjectRef, cue_id: str, set_: dict, expect: dict, running: set[str]) -> dict:
    project = load_story(ref)
    plan, _, _ = vsound._music_plan(project)
    if plan is not None or not (ref.path / "music.yaml").is_file():
        vsound.story_music_cue(ref, project, cue_id)                      # unknown cue -> NotFound
    # a plan that does not parse is left to the library, which answers "fix music.yaml first"
    result = sedit.edit_music_cue(load_story(ref), cue_id, set_, expect)
    detail = vsound.story_music_cue(ref, load_story(ref), cue_id)
    detail.row.running = cue_id in running
    return _answer(detail, result, result.notes + _running_note(cue_id, running))


def story_sound(ref: ProjectRef, cue_id: str, set_: dict, expect: dict, running: set[str]) -> dict:
    project = load_story(ref)
    plan, _ = vsound._story_plan(project)
    if plan is not None or not (ref.path / "sound.yaml").is_file():
        vsound.story_sound_cue(ref, project, cue_id)                      # unknown cue -> NotFound
    # a plan that does not parse is left to the library, which answers "fix sound.yaml first"
    result = sedit.edit_sound_cue(load_story(ref), cue_id, set_, expect)
    detail = vsound.story_sound_cue(ref, load_story(ref), cue_id)
    detail.row.running = cue_id in running
    return _answer(detail, result, result.notes + _running_note(cue_id, running))
