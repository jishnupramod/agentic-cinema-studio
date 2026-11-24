"""Film freshness: whether each approved take still matches the shot as it is now.

New takes record a `basis` (12-character digests of what you control: action, camera, style, tokens, reference
images, duration, the source keyframe or previous video). This module compares a take's basis with the project
now. It is read-only: it never creates files or folders in the project."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from .audio.lines import LineProblem, shot_line
from .audio.takes import DialogueTake
from .audio.engines import canonical_engine
from .audio.voices import load_voice, reference_path
from .models import Shot, TakeRecord
from .project import Project, ProjectError
from .prompts import keyframe_prompt, motion_prompt

FreshState = Literal["none", "fresh", "stale"]

TEXT_CHANGED = "action or camera changed"
LOOK_CHANGED = "style, characters, location or their tokens changed"
REFS_CHANGED = "a reference image changed"
SOURCE_CHANGED = "the previous shot's video changed"
OTHER_KEYFRAME = "made from another keyframe"
MOTION_CHANGED = "action, camera or style reminder changed"
DURATION_CHANGED = "duration changed"
PROMPT_CHANGED = "prompt changed"
KEYFRAME_STALE = "its keyframe is stale"
LINE_CHANGED = "line changed"
VOICE_CHANGED = "voice changed"
VOICE_ENGINE_CHANGED = "made with another voice engine"


@dataclass(frozen=True)
class Freshness:
    state: FreshState
    reason: str = ""


_NONE = Freshness("none")
_FRESH = Freshness("fresh")


@dataclass(frozen=True)
class ShotFreshness:
    keyframe: Freshness
    video: Freshness
    dialogue: Freshness

    def stale(self) -> dict[str, str]:
        """{kind: reason} for the stale kinds only, in keyframe, video, dialogue order."""
        kinds = {"keyframe": self.keyframe, "video": self.video, "dialogue": self.dialogue}
        return {kind: f.reason for kind, f in kinds.items() if f.state == "stale"}


# --- digests -------------------------------------------------------------------------

def digest(value) -> str:
    raw = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:12]


_SHA_CACHE: dict[tuple[str, int, int], str] = {}


def file_sha(path: Path) -> str | None:
    """sha256 of the file's bytes, or None when it is missing. Cached by (resolved path, size, mtime_ns)."""
    path = Path(path)
    try:
        st = path.stat()
    except OSError:
        return None
    if not path.is_file():
        return None
    key = (str(path.resolve()), st.st_size, st.st_mtime_ns)
    sha = _SHA_CACHE.get(key)
    if sha is None:
        try:
            sha = hashlib.sha256(path.read_bytes()).hexdigest()
        except OSError:
            return None
        _SHA_CACHE[key] = sha
    return sha


# --- basis ---------------------------------------------------------------------------

def _text(shot: Shot) -> str:
    return digest([shot.action, shot.camera])


def _look(project: Project, shot: Shot) -> str:
    tokens = [project.characters[c].tokens if c in project.characters else None for c in shot.characters]
    location = ""
    if shot.location:
        loc = project.locations.get(shot.location)
        location = loc.tokens if loc else None
    return digest([project.style.preamble, project.style.negative, tokens, location])


def _refs(project: Project, rel_paths: list[str]) -> str:
    return digest([[rel, file_sha(project.root / rel)] for rel in rel_paths])


def _motion(project: Project, shot: Shot) -> str:
    return digest([shot.action, shot.camera, project.style.reminder])


def keyframe_basis(project: Project, shot: Shot, refs: list[Path]) -> dict[str, str]:
    rels = [str(Path(r).relative_to(project.root)) for r in refs]
    return {"text": _text(shot), "look": _look(project, shot), "refs": _refs(project, rels)}


def chained_basis(prev_shot_id: str, video_take_id: str) -> dict[str, str]:
    return {"source": f"{prev_shot_id}/{video_take_id}"}


def video_basis(project: Project, shot: Shot, duration: float, source_keyframe: str) -> dict[str, str]:
    return {"text": _motion(project, shot), "duration": f"{duration:g}", "keyframe": source_keyframe}


# --- one take ------------------------------------------------------------------------

def _override_text(rec: TakeRecord) -> str | None:
    return rec.overrides.prompt if rec.overrides else None


def _current_source(project: Project, shot: Shot) -> str | None:
    prev = project.previous_shot(shot.id)
    if prev is None or not prev.approved.video:
        return None
    return f"{prev.id}/{prev.approved.video}"


def _legacy_source(rec: TakeRecord) -> str | None:
    """A chained take's source from its refs[0], `takes/<shot>/video/<vNNN>_last.png`."""
    if not rec.refs:
        return None
    parts = Path(rec.refs[0]).parts
    if len(parts) != 4 or parts[0] != "takes" or parts[2] != "video" or not parts[3].endswith("_last.png"):
        return None
    return f"{parts[1]}/{parts[3].removesuffix('_last.png')}"


def _keyframe_staleness(project: Project, shot: Shot, rec: TakeRecord) -> str | None:
    if rec.source == "chained":
        source = rec.basis.get("source") if rec.basis is not None else _legacy_source(rec)
        return SOURCE_CHANGED if source != _current_source(project, shot) else None
    if rec.basis is None:
        try:
            prompt = keyframe_prompt(project, shot, _override_text(rec))
        except KeyError:                      # a character or location no longer in the bible
            return PROMPT_CHANGED
        if rec.prompt != prompt or rec.negative != project.style.negative:
            return PROMPT_CHANGED
        return None
    if rec.basis.get("text") != _text(shot):
        return TEXT_CHANGED
    if rec.basis.get("look") != _look(project, shot):
        return LOOK_CHANGED
    if rec.basis.get("refs") != _refs(project, rec.refs):
        return REFS_CHANGED
    return None


def _video_staleness(project: Project, shot: Shot, rec: TakeRecord) -> str | None:
    if rec.source_keyframe != shot.approved.keyframe:
        return OTHER_KEYFRAME
    if rec.basis is None:
        return PROMPT_CHANGED if rec.prompt != motion_prompt(project, shot, _override_text(rec)) else None
    if rec.basis.get("text") != _motion(project, shot):
        return MOTION_CHANGED
    proposal = (shot.approved.video != rec.take_id and rec.overrides is not None
                and rec.overrides.duration is not None)
    if not proposal and rec.basis.get("duration") != f"{shot.duration:g}":
        return DURATION_CHANGED
    return None


def take_staleness(project: Project, shot: Shot, rec: TakeRecord) -> str | None:
    """Why this take no longer matches the shot as it is now, or None when it is fresh."""
    if rec.kind == "keyframe":
        return _keyframe_staleness(project, shot, rec)
    return _video_staleness(project, shot, rec)


# --- one shot ------------------------------------------------------------------------

def _sidecar(project: Project, shot_id: str, kind: str, take_id: str) -> Path:
    # Built by hand: Project.take_dir and audio.takes.dialogue_dir create the folder.
    return project.root / "takes" / shot_id / kind / f"{take_id}.json"


def _approved_take(project: Project, shot: Shot, kind: str, take_id: str | None) -> TakeRecord | None:
    if not take_id:
        return None
    path = _sidecar(project, shot.id, kind, take_id)
    if not path.is_file():
        return None
    return TakeRecord.model_validate_json(path.read_text())


def _judge(project: Project, shot: Shot, rec: TakeRecord | None) -> Freshness:
    if rec is None:
        return _NONE
    reason = take_staleness(project, shot, rec)
    return Freshness("stale", reason) if reason else _FRESH


def _dialogue_freshness(project: Project, shot: Shot) -> Freshness:
    if not shot.dialogue or not shot.approved.dialogue:
        return _NONE
    try:
        line = shot_line(project, shot)
    except LineProblem:
        return _NONE
    if line is None:
        return _NONE
    path = _sidecar(project, shot.id, "dialogue", shot.approved.dialogue)
    if not path.is_file():
        return _NONE
    rec = DialogueTake.model_validate_json(path.read_text())
    if rec.text != line.text:
        return Freshness("stale", LINE_CHANGED)
    # file_sha is voice_hash (the sha256 of reference.wav's bytes, None when missing), cached across reads.
    if rec.voice_hash != file_sha(reference_path(project.root, line.speaker_id)):
        return Freshness("stale", VOICE_CHANGED)
    # "omnivoice" and "voicestudio:omnivoice" are one engine; a take is stale only when the engine really differs.
    try:
        spec = load_voice(project.root, line.speaker_id)
    except ProjectError:
        return _FRESH   # a broken voice.yaml: can't tell the engine (line_status reports the file)
    want = (spec.engine if spec is not None else None) or project.film.audio.engine
    if canonical_engine(rec.engine) != canonical_engine(want):
        return Freshness("stale", VOICE_ENGINE_CHANGED)
    return _FRESH


def shot_freshness(project: Project, shot: Shot) -> ShotFreshness:
    keyframe = _judge(project, shot, _approved_take(project, shot, "keyframe", shot.approved.keyframe))
    video = _judge(project, shot, _approved_take(project, shot, "video", shot.approved.video))
    if keyframe.state == "stale" and video.state != "none":
        # Redo the keyframe first: the video follows from it, whatever else changed.
        video = Freshness("stale", KEYFRAME_STALE)
    return ShotFreshness(keyframe=keyframe, video=video, dialogue=_dialogue_freshness(project, shot))


# --- the project ---------------------------------------------------------------------

def stale_set(project: Project) -> dict[str, str]:
    """{"<shot id>: <kind>": reason} for every stale approval, in shot order."""
    out: dict[str, str] = {}
    for shot in project.shots:
        for kind, reason in shot_freshness(project, shot).stale().items():
            out[f"{shot.id}: {kind}"] = reason
    return out


def stale_warnings(project: Project) -> list[str]:
    """One line per stale approval: "s01_sh02: keyframe is stale (action or camera changed)"."""
    return [f"{key} is stale ({reason})" for key, reason in stale_set(project).items()]
