"""FilmSoundPlanner: headless `claude` calls that draft a film's sound — one text-only call for ambience over runs of
shots, then one call per scene that watches the approved clips' frames and times effects. FakeFilmSoundPlanner is the
deterministic, no-LLM stand-in."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from . import BrainError
from .runner import BrainCall, ClaudeRunner


@dataclass(frozen=True)
class ShotBrief:
    id: str
    scene: str
    length_s: float
    action: str
    camera: str
    characters: list[str]
    location: str                    # "Name — tokens", or "-"
    dialogue: str | None
    frames: list[tuple[str, Path]] = field(default_factory=list)   # (timestamp label, image)


@dataclass(frozen=True)
class AmbienceDraft:
    first: str
    last: str
    prompt: str


@dataclass(frozen=True)
class EffectDraft:
    shot: str
    at: float
    seconds: float
    prompt: str


class FilmSoundPlanner(Protocol):
    name: str

    def ambience(self, title: str, style: str, shots: list[ShotBrief]) -> list[AmbienceDraft]: ...

    def effects(self, title: str, style: str, scene: str, shots: list[ShotBrief]) -> list[EffectDraft]: ...


def _array(item_props: dict) -> dict:
    return {"type": "array", "items": {"type": "object", "additionalProperties": False,
                                       "required": list(item_props), "properties": item_props}}


AMBIENCE_SCHEMA: dict = {
    "type": "object", "additionalProperties": False, "required": ["ambience"],
    "properties": {"ambience": _array({"first": {"type": "string"}, "last": {"type": "string"},
                                       "prompt": {"type": "string"}})},
}
EFFECTS_SCHEMA: dict = {
    "type": "object", "additionalProperties": False, "required": ["effects"],
    "properties": {"effects": _array({"shot": {"type": "string"}, "at": {"type": "number"},
                                      "seconds": {"type": "number"}, "prompt": {"type": "string"}})},
}

AMBIENCE_SYSTEM = (
    "You design the background sound for a short animated film: a quiet ambience bed under runs of shots. You "
    "receive the shots in order (id | scene | location | characters | action).\n"
    "Give each run of shots where the film is somewhere one item from `first` to `last` (shot ids, inclusive, in "
    "film order, never overlapping; runs may touch). A run usually follows one location and may cross scenes when the "
    "place does not change. Leave out shots with no real place. Describe the place's sound literally and concretely, "
    "as a sound designer would brief a sound library (\"quiet countryside morning, distant birds, light breeze in "
    "grass\"): sounds of the place only — never music, singing or voices. Name only what is heard: the sound model "
    "turns every word into sound, so never write what is absent (no \"no music\", \"no speech\" or \"without "
    "voices\"). It sits quietly under dialogue. Reply only through the structured output."
)

EFFECTS_SYSTEM = (
    "You add sound effects to the shots of one scene of an animated film. Each shot lists its length and the file "
    "paths of frames sampled from its clip, labelled with their time in seconds. Read every listed frame with the "
    "Read tool before deciding; read them all in one parallel batch of Read calls.\n"
    "Give an effect only for a clearly audible on-screen event or continuous action: footsteps, a door, paper, "
    "water, an object set down. At most one effect per shot, and none when nothing audible happens; most quiet shots "
    "get none. `shot` is the shot id; `at` is the seconds into the shot when the sound starts, read from the frames' "
    "timestamps; `seconds` is how long the sound lasts, 1 to 10. Describe one sound literally (\"running footsteps "
    "on dirt, then paper rustling\"): never music or voices. Name only what is heard: the sound model turns every "
    "word into sound, so never write what is absent (no \"no music\", \"no speech\" or \"without voices\"). "
    "Mouths moving are not sounds: dialogue is voiced separately. Reply only through the structured output."
)


def _shot_line(b: ShotBrief) -> str:
    return (f"{b.id} | {b.scene} | {b.location} | {', '.join(b.characters) or '-'} | {b.action}")


def _style(title: str, style: str) -> str:
    return f"Film title: {title}\nStyle: {style or '(none given)'}"


def _effects_section(b: ShotBrief) -> str:
    lines = [f"SHOT {b.id} — {b.length_s:.2f} s", f"action: {b.action}", f"camera: {b.camera or '-'}",
             f"location: {b.location}", f"characters: {', '.join(b.characters) or '-'}"]
    if b.dialogue:
        lines.append(f"dialogue (voiced separately): {b.dialogue}")
    lines.append("frames:")
    lines += [f"  {label}: {path}" for label, path in b.frames]
    return "\n".join(lines)


def _items(reply, key: str) -> list[dict]:
    if not isinstance(reply, dict) or not isinstance(reply.get(key), list):
        raise BrainError("invalid_reply", f"the sound plan reply has no {key} list")
    return [x for x in reply[key] if isinstance(x, dict)]


class ClaudeFilmSoundPlanner:
    name = "claude"

    def __init__(self, runner: ClaudeRunner) -> None:
        self.runner = runner

    def ambience(self, title: str, style: str, shots: list[ShotBrief]) -> list[AmbienceDraft]:
        prompt = "\n".join([_style(title, style), "Shots:", *(_shot_line(b) for b in shots)])
        reply = self.runner.ask(prompt, AMBIENCE_SCHEMA, AMBIENCE_SYSTEM, BrainCall("sound_ambience", "-", "-"))
        out = []
        for x in _items(reply, "ambience"):
            if all(isinstance(x.get(k), str) for k in ("first", "last", "prompt")):
                out.append(AmbienceDraft(x["first"], x["last"], x["prompt"]))
        return out

    def effects(self, title: str, style: str, scene: str, shots: list[ShotBrief]) -> list[EffectDraft]:
        prompt = "\n\n".join([_style(title, style), f"SCENE {scene}", *(_effects_section(b) for b in shots)])
        reply = self.runner.ask(prompt, EFFECTS_SCHEMA, EFFECTS_SYSTEM, BrainCall("sound_effects", scene, "-"))
        out = []
        for x in _items(reply, "effects"):
            num = all(isinstance(x.get(k), (int, float)) and not isinstance(x.get(k), bool) for k in ("at", "seconds"))
            if num and isinstance(x.get("shot"), str) and isinstance(x.get("prompt"), str):
                out.append(EffectDraft(x["shot"], float(x["at"]), float(x["seconds"]), x["prompt"]))
        return out


class FakeFilmSoundPlanner:
    name = "fake"

    def ambience(self, title: str, style: str, shots: list[ShotBrief]) -> list[AmbienceDraft]:
        return [AmbienceDraft(shots[0].id, shots[-1].id, "soft room tone, distant birds")] if shots else []

    def effects(self, title: str, style: str, scene: str, shots: list[ShotBrief]) -> list[EffectDraft]:
        return [EffectDraft(shots[0].id, 0.5, 2.0, "soft footsteps on a wooden floor")] if shots else []
