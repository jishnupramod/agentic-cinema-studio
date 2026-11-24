"""Sound takes shared by storykit and filmkit: generate with the sound backend, prepare (trim, level), check (words,
silence, gaps), record as YAML, rank, and the pick state. Callers own their plans, folders and picks."""
from __future__ import annotations

import hashlib
import json
import random
import re
import tempfile
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

import yaml
from pydantic import Field, ValidationError

from ..backends import BackendError
from ..media import MediaError
from ..models import SoundConfig, _Strict
from ..project import atomic_write_text
from .backend import VoiceBackend, VoiceError
from .mix import LOOP_CROSS_S  # noqa: F401  (re-exported: storykit imports it from here)
from .prep import duration_of, find_gaps, level_bed, level_effect, to_check_wav, trim_silence
from .sfx import MAX_SEED, SoundBackend, SoundBackendDown, SoundJob

Kind = Literal["ambience", "effect"]
MAX_AMBIENCE_S = 120.0
AMBIENCE_MARGIN_S = 5.0
MIN_SOUND_S = 0.2
_TAKE_RE = re.compile(r"^x(\d{3,})(?:\.|$)")
_STEM_RE = re.compile(r"^x\d{3,}$")


class SoundTake(_Strict):
    take_id: str = Field(pattern=r"^x\d{3,}$")
    cue: str
    kind: Kind
    prompt: str
    model: str
    seed: int
    requested_s: float
    inputs_hash: str
    outcome: Literal["ok", "failed"] = "ok"
    error: str | None = None
    file: str | None = None
    ready: str | None = None
    prepared_s: float | None = None
    level_lufs: float | None = None
    transcript_words: int | None = None
    gaps: list[tuple[float, float]] = Field(default_factory=list)
    verdict: Literal["pass", "fail", "unchecked"] | None = None
    reasons: list[str] = Field(default_factory=list)
    elapsed_s: float | None = None
    created: str


@dataclass
class SoundOutcome:
    cue: str
    made: int
    candidates: list[str] = field(default_factory=list)
    state: str = "none"
    note: str = ""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def sound_hash(kind: Kind, prompt: str, model: str, seconds: float | None) -> str:
    data: dict = {"kind": kind, "prompt": prompt.strip(), "model": model}
    if kind == "effect":
        data["seconds"] = seconds
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()[:12]


def requested_seconds(kind: Kind, seconds: float | None, span_s: float | None) -> float:
    if kind == "effect":
        return float(seconds)
    need = span_s if span_s is not None else 30.0
    return round(min(MAX_AMBIENCE_S, need + AMBIENCE_MARGIN_S), 2)


def level_file(kind: Kind, src: Path, dst: Path, lufs: float) -> None:
    """Ambience is a steady bed (compressed and loudnormed); an effect gets one linear gain (no compression)."""
    if kind == "ambience":
        level_bed(src, dst, bed_lufs=lufs)
    else:
        level_effect(src, dst, lufs=lufs)


def next_take_id(folder: Path) -> str:
    top = 0
    folder = Path(folder)
    if folder.is_dir():
        for f in folder.iterdir():
            m = _TAKE_RE.match(f.name)
            if m:
                top = max(top, int(m.group(1)))
    return f"x{top + 1:03d}"


def _write(folder: Path, take: SoundTake) -> None:
    atomic_write_text(Path(folder) / f"{take.take_id}.yaml",
                      yaml.safe_dump(take.model_dump(mode="json"), sort_keys=False, allow_unicode=True))


def read_takes(folder: Path) -> list[SoundTake]:
    folder = Path(folder)
    if not folder.is_dir():
        return []
    out = []
    for f in sorted(folder.glob("*.yaml")):
        if _STEM_RE.match(f.stem):
            try:
                out.append(SoundTake.model_validate(yaml.safe_load(f.read_text())))
            except (ValidationError, yaml.YAMLError) as e:
                raise ValueError(f"{f}: {e}") from e
    return out


def make_take(folder: Path, backend: SoundBackend, voice: VoiceBackend, *, cue_id: str, kind: Kind, prompt: str,
              seconds: float | None, span_s: float | None, model: str, lufs: float, cfg: SoundConfig) -> SoundTake:
    d = Path(folder)
    d.mkdir(parents=True, exist_ok=True)
    take_id = next_take_id(d)
    fields = dict(take_id=take_id, cue=cue_id, kind=kind, prompt=prompt, model=model,
                  seed=random.randrange(MAX_SEED), requested_s=requested_seconds(kind, seconds, span_s),
                  inputs_hash=sound_hash(kind, prompt, model, seconds))
    t0 = time.monotonic()

    def failed(error: str, file: str | None = None) -> SoundTake:
        take = SoundTake(outcome="failed", error=error, file=file, elapsed_s=round(time.monotonic() - t0, 2),
                         created=_now(), **fields)
        _write(d, take)
        return take

    try:
        raw = backend.generate(SoundJob(prompt, fields["requested_s"], fields["seed"], d / f"{take_id}.wav"))
    except SoundBackendDown as e:
        failed(str(e))
        raise
    except BackendError as e:
        return failed(str(e))
    trim, ready = d / f"{take_id}.trim.wav", d / f"{take_id}.ready.wav"
    level = lufs
    try:
        trim_silence(raw, trim, silence_db=cfg.silence_db)
        level_file(kind, trim, ready, level)
        prepared = duration_of(ready)
        if kind == "ambience" and prepared < 2 * LOOP_CROSS_S:
            return failed(f"too short to loop: {prepared:.1f} s", raw.name)
        gaps: list[tuple[float, float]] = []
        if kind == "ambience":
            played = min(prepared, span_s if span_s is not None else prepared)
            gaps = [(a, min(b, played)) for a, b in find_gaps(trim, silence_db=cfg.silence_db, min_s=cfg.gap_s)
                    if a < played]
    except MediaError as e:
        return failed(str(e), raw.name)

    reasons: list[str] = []
    hard: list[str] = []
    words: int | None = None
    unchecked = False
    fatal: VoiceError | None = None
    with tempfile.TemporaryDirectory(prefix=".check-", dir=d) as tmp:
        wav = Path(tmp) / "check.wav"
        try:
            to_check_wav(ready, wav)
            words = len(voice.transcribe(wav, "en").split())
        except (VoiceError, MediaError) as e:
            unchecked = True
            reasons.append(f"could not check: {getattr(e, 'message', e)}")
            if isinstance(e, VoiceError) and e.fatal:
                fatal = e
    if words is not None and words > cfg.max_words:
        hard.append(f"{words} words heard")
    if prepared < MIN_SOUND_S:
        hard.append(f"only {prepared:.2f} s of sound")
    hard += [f"gap {a:.1f}–{b:.1f} s" for a, b in gaps]
    verdict = "fail" if hard else ("unchecked" if unchecked else "pass")
    take = SoundTake(outcome="ok", file=raw.name, ready=ready.name, prepared_s=round(prepared, 3), level_lufs=level,
                     transcript_words=words, gaps=gaps, verdict=verdict, reasons=hard + reasons,
                     elapsed_s=round(time.monotonic() - t0, 2), created=_now(), **fields)
    _write(d, take)
    if fatal is not None:
        raise fatal
    return take


def candidates(takes: list[SoundTake], inputs_hash: str) -> list[SoundTake]:
    return [t for t in takes if t.outcome == "ok" and t.inputs_hash == inputs_hash]


def rank(takes: list[SoundTake]) -> tuple[SoundTake, str] | None:
    if not takes:
        return None
    order = {"pass": 0, "unchecked": 1, "fail": 2}
    best = min(takes, key=lambda t: (order[t.verdict or "fail"], int(t.take_id[1:])))
    if best.verdict == "pass":
        return best, "passed"
    if best.verdict == "unchecked":
        return best, "not checked"
    return best, f"failed: {'; '.join(best.reasons)}"


def pick_state(takes: list[SoundTake], pick: str | None, inputs_hash: str) -> str:
    if pick is None:
        return "none"
    take = next((t for t in takes if t.take_id == pick), None)
    if take is None or take.outcome != "ok" or take.inputs_hash != inputs_hash:
        return "stale"
    return "needs_you" if take.verdict == "fail" else "fresh"


def ready_audio(folder: Path, take: SoundTake, kind: Kind, lufs: float) -> Path | None:
    """The take's prepared sound at `lufs`, re-levelled into xNNN.ready<lufs>.wav (from the trimmed file when it is
    still there) when the take was prepared at another level. None when the files are gone."""
    d = Path(folder)
    ready = d / (take.ready or "")
    if take.level_lufs is not None and abs(take.level_lufs - lufs) < 0.05:
        return ready if take.ready and ready.is_file() else None
    out = d / f"{take.take_id}.ready{lufs:.1f}.wav"
    if out.is_file():
        return out
    src = d / f"{take.take_id}.trim.wav"
    if not src.is_file():
        src = ready
    if not src.is_file():
        return None
    try:
        level_file(kind, src, out, lufs)
    except MediaError as e:
        raise MediaError(f"cannot level {src} to {lufs:g} LUFS: {e}") from e
    return out
