"""Field specs for the editors: the server describes each form so the rules live in one place. Values and
options come from the (read-only) project passed in."""
from __future__ import annotations

from typing import Any, Literal, get_args

from filmkit.models import Shot
from filmkit.project import Project
from pydantic import BaseModel, ConfigDict
from storykit.models import Beat, Move
from storykit.music.plan import KEYS
from storykit.project import StoryProject


class EditField(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str
    label: str
    kind: Literal["text", "textarea", "number", "select", "multiselect", "map"]
    value: Any
    options: list[str] | None = None
    nullable: bool = False
    min: float | None = None
    max: float | None = None
    help: str | None = None


class StyleDetail(BaseModel):
    model_config = ConfigDict(extra="forbid")

    edit: list[EditField]


def shot_fields(project: Project, shot: Shot) -> list[EditField]:
    return [
        EditField(path="action", label="Action", kind="textarea", value=shot.action),
        EditField(path="camera", label="Camera", kind="text", value=shot.camera),
        EditField(path="duration", label="Duration (s)", kind="number", value=shot.duration, min=0.5, max=60),
        EditField(path="dialogue", label="Dialogue", kind="text", value=shot.dialogue, nullable=True,
                  help="SPEAKER: (delivery) line"),
        EditField(path="characters", label="Characters", kind="multiselect", value=list(shot.characters),
                  options=list(project.characters)),
        EditField(path="location", label="Location", kind="select", value=shot.location, nullable=True,
                  options=list(project.locations)),
    ]


def character_fields(project: Project, cid: str) -> list[EditField]:
    c = project.characters[cid]
    return [EditField(path="description", label="Description", kind="textarea", value=c.description),
            EditField(path="tokens", label="Tokens", kind="textarea", value=c.tokens)]


def location_fields(project: Project, lid: str) -> list[EditField]:
    return [EditField(path="tokens", label="Tokens", kind="textarea", value=project.locations[lid].tokens)]


def style_fields(project: Project) -> list[EditField]:
    s = project.style
    return [EditField(path="preamble", label="Preamble", kind="textarea", value=s.preamble),
            EditField(path="negative", label="Negative", kind="textarea", value=s.negative),
            EditField(path="reminder", label="Reminder", kind="textarea", value=s.reminder)]


def film_cue_fields(project: Project, cue) -> list[EditField]:
    shots = [s.id for s in project.shots]
    prompt = EditField(path="prompt", label="Prompt", kind="textarea", value=cue.prompt)
    if hasattr(cue, "first"):
        return [prompt,
                EditField(path="first", label="First shot", kind="select", value=cue.first, options=shots),
                EditField(path="last", label="Last shot", kind="select", value=cue.last, options=shots)]
    return [prompt,
            EditField(path="shot", label="Shot", kind="select", value=cue.shot, options=shots),
            EditField(path="at", label="At (s)", kind="number", value=cue.at, min=0),
            EditField(path="seconds", label="Seconds", kind="number", value=cue.seconds, min=1, max=10)]


# --- story ---------------------------------------------------------------------------------------------------

def beat_fields(project: StoryProject, beat: Beat) -> list[EditField]:
    cast = project.cast()
    if beat.kind == "image":
        out = [EditField(path="picture", label="Picture", kind="textarea", value=beat.picture),
               EditField(path="cast", label="Cast", kind="multiselect", value=list(beat.cast),
                         options=list(cast), max=3, help="up to 3"),
               EditField(path="move", label="Move", kind="select", value=beat.move, options=list(get_args(Move))),
               EditField(path="overlay", label="Overlay", kind="text", value=beat.overlay, nullable=True)]
        if not beat.lines:
            out.append(EditField(path="hold", label="Hold (s)", kind="number", value=beat.hold, min=0.5))
    else:
        card = beat.card
        out = [EditField(path="card.title", label="Title", kind="text", value=card.title),
               EditField(path="card.subtitle", label="Subtitle", kind="text", value=card.subtitle),
               EditField(path="card.heading", label="Heading", kind="text", value=card.heading),
               EditField(path="card.body", label="Body", kind="textarea", value=card.body)]
    speakers = [cid for cid, e in cast.items() if e.kind != "place"]
    for n, line in enumerate(beat.lines, 1):
        out.append(EditField(path=f"lines.{n}.speaker", label=f"Line {n} speaker", kind="select",
                             value=line.speaker, options=speakers))
        out.append(EditField(path=f"lines.{n}.text", label=f"Line {n} text", kind="textarea", value=line.text))
    return out


def story_cast_fields(project: StoryProject, cid: str) -> list[EditField]:
    e = project.cast()[cid]
    return [EditField(path="name", label="Name", kind="text", value=e.name),
            EditField(path="description", label="Description", kind="textarea", value=e.description)]


def settings_fields(project: StoryProject) -> list[EditField]:
    s = project.story
    return [EditField(path="style", label="Style", kind="textarea", value=s.style),
            EditField(path="negative", label="Negative", kind="textarea", value=s.negative),
            EditField(path="pronounce", label="Pronunciations", kind="map", value=dict(s.pronounce),
                      help="word \u2192 how to say it")]


def music_cue_fields(project: StoryProject, cue) -> list[EditField]:
    return [EditField(path="tags", label="Tags", kind="textarea", value=cue.tags),
            EditField(path="bpm", label="BPM", kind="number", value=cue.bpm, min=40, max=200),
            EditField(path="key", label="Key", kind="select", value=cue.key, options=list(KEYS))]


def story_cue_fields(project: StoryProject, cue) -> list[EditField]:
    board = project.storyboard()
    beats = [b.id for b in board.beats] if board else []
    prompt = EditField(path="prompt", label="Prompt", kind="textarea", value=cue.prompt)
    if hasattr(cue, "first"):
        return [prompt,
                EditField(path="first", label="First beat", kind="select", value=cue.first, options=beats),
                EditField(path="last", label="Last beat", kind="select", value=cue.last, options=beats)]
    return [prompt,
            EditField(path="beat", label="Beat", kind="select", value=cue.beat, options=beats),
            EditField(path="at", label="At (s)", kind="number", value=cue.at, min=0),
            EditField(path="seconds", label="Seconds", kind="number", value=cue.seconds, min=1, max=10)]


class SettingsDetail(BaseModel):
    model_config = ConfigDict(extra="forbid")

    edit: list[EditField]
