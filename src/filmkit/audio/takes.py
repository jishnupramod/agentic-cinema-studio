"""DialogueTake sidecars in takes/<shot>/dialogue/, ids dNNN, listing."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Literal

from pydantic import Field

from ..models import _Strict
from ..project import ProjectError, atomic_write_text

_DIALOGUE_NUM_RE = re.compile(r"^d(\d{3,})")
_DIALOGUE_SIDECAR_RE = re.compile(r"^d\d{3,}\.json$")


class DialogueTake(_Strict):
    take_id: str = Field(pattern=r"^d\d{3,}$")
    shot_id: str
    outcome: Literal["ok", "failed"]
    error: str | None = None
    file: str | None = None
    speaker: str
    text: str
    delivery: str | None = None
    delivery_applied: str | None = None      # the engine's instruct words the hint became
    delivery_ignored: list[str] = []         # parts of the hint the engine has no word for
    engine: str
    seed: int | None = None
    target_duration: float | None = None
    duration: float | None = None
    voice_hash: str | None = None
    transcript: str | None = None
    wer: float | None = None
    verdict: Literal["pass", "fail"] | None = None
    reasons: list[str] = []
    elapsed_s: float | None = None
    created: str | None = None


def dialogue_dir(root: Path, shot_id: str) -> Path:
    d = Path(root) / "takes" / shot_id / "dialogue"
    d.mkdir(parents=True, exist_ok=True)
    return d


def next_dialogue_id(root: Path, shot_id: str) -> str:
    # Scan every file for this shot (sidecars *and* media, e.g. a stray dNNN.wav left behind
    # by a job that crashed before its sidecar was written) and use max(existing take
    # number) + 1, so a deleted or orphaned take is never reused/overwritten.
    max_n = 0
    for f in dialogue_dir(root, shot_id).iterdir():
        if not f.is_file() or f.name[0] != "d":
            continue
        m = _DIALOGUE_NUM_RE.match(f.name)
        if m:
            max_n = max(max_n, int(m.group(1)))
    return f"d{max_n + 1:03d}"


def write_dialogue_take(root: Path, rec: DialogueTake) -> None:
    path = dialogue_dir(root, rec.shot_id) / f"{rec.take_id}.json"
    atomic_write_text(path, rec.model_dump_json(indent=2))


def read_dialogue_take(root: Path, shot_id: str, take_id: str) -> DialogueTake:
    path = dialogue_dir(root, shot_id) / f"{take_id}.json"
    if not path.exists():
        raise ProjectError(f"shot '{shot_id}' has no dialogue take '{take_id}'")
    return DialogueTake.model_validate_json(path.read_text())


def list_dialogue_takes(root: Path, shot_id: str) -> list[DialogueTake]:
    files = sorted(f for f in dialogue_dir(root, shot_id).glob("d*.json")
                   if _DIALOGUE_SIDECAR_RE.match(f.name))
    return [DialogueTake.model_validate_json(f.read_text()) for f in files]


def save_wav(path: Path, data: bytes) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)
