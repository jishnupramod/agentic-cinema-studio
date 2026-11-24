"""The dialogue loop: speak each shot's line in its character's voice, transcribe it back,
check it against the script, and retake within a file-based budget. It never approves
anything and never calls an LLM; it only recommends a take for a human to listen to.

Progress is read back from the take sidecars, so an interrupted run resumes by calling
the same function again. A take is saved in two steps: the WAV plus a sidecar with no
verdict right after synthesis, then the sidecar again with the check. A sidecar without a
verdict is checked on the next run, never regenerated, and it counts toward the budget.
"""

from __future__ import annotations

import random
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from .. import media
from ..freshness import shot_freshness
from ..models import Shot
from ..project import Project, ProjectError
from .backend import VoiceBackend, VoiceError
from .check import DROPPED_REASON, check_take, is_length_only
from .engines import canonical_engine, parse_engine
from .lines import DialogueLine, LineProblem, shot_line
from .takes import (
    DialogueTake,
    dialogue_dir,
    list_dialogue_takes,
    next_dialogue_id,
    save_wav,
    write_dialogue_take,
)
from .voice_worker import Fatal, qwen_language
from .voices import VoiceSpec, _resolved_language, load_voice, reference_path, voice_hash, voice_ready

Flag = Literal["pass", "needs_you", "skipped", "approved"]

SPLIT_REASON = "line too long for one clip — split it"
BUDGET_REASON = "take budget used up"
_SAME_TARGET_S = 1e-6


@dataclass
class DialogueOutcome:
    shot_id: str
    speaker: str | None
    recommended: str | None            # take id
    flag: Flag
    reason: str = ""


@dataclass
class DialogueResult:
    outcomes: list[DialogueOutcome] = field(default_factory=list)
    stopped: str | None = None         # message of the fatal VoiceError that ended the run
    takes_generated: int = 0
    takes_failed: int = 0


@dataclass
class _Job:
    shot: Shot
    line: DialogueLine
    spec: VoiceSpec
    vhash: str
    engine: str
    language: str | None
    attempts: list[DialogueTake]


@dataclass
class LineStatus:
    """Everything there is to know about one shot's dialogue line before any take is
    generated -- the single view of "is this line usable, and why not" shared by the
    dialogue loop (`_plan`) and the dialogue report, so the two never drift apart on
    what counts as skipped and why.

    `reason` is None exactly when the line is ready to record: parsed, resolved to a
    character on the shot, and that character's voice is usable (a design voice that
    has been approved, or a clone with `ref_text`). Otherwise it explains why not --
    including a malformed `voice.yaml`, which is reported rather than raised."""
    shot_id: str
    line: DialogueLine | None
    speaker: str | None
    spec: VoiceSpec | None
    vhash: str | None
    reason: str | None


def line_status(project: Project, shot: Shot) -> LineStatus:
    """Parse and resolve `shot.dialogue`, then check its speaker's voice is ready to record.
    Never raises: a malformed `voice.yaml` (or any other `ProjectError` reading the voice)
    becomes `reason`, exactly like an unparseable line or a not-yet-ready voice."""
    try:
        line = shot_line(project, shot)
    except LineProblem as e:
        return LineStatus(shot.id, None, None, None, None, e.message)
    if line is None:
        return LineStatus(shot.id, None, None, None, None, "no dialogue")

    cid = line.speaker_id
    try:
        problem = voice_ready(project.root, cid)
        spec = load_voice(project.root, cid)
    except ProjectError as e:
        return LineStatus(shot.id, line, cid, None, None, str(e))

    vhash = voice_hash(project.root, cid)
    if problem is None and vhash is None:
        problem = "no reference.wav — run voices audition / approve"
    if problem is not None:
        return LineStatus(shot.id, line, cid, spec, vhash, f"voice for {cid} not ready: {problem}")
    return LineStatus(shot.id, line, cid, spec, vhash, None)


def _take_number(take: DialogueTake) -> int:
    return int(take.take_id[1:])


def attempts_for_line(root: Path, shot_id: str, line: DialogueLine, vhash: str,
                      engine: str) -> list[DialogueTake]:
    """The shot's dialogue takes (ok and failed) made with this voice, this engine and for this
    text, in take order. A changed line, a replaced reference.wav or another engine starts a
    fresh set."""
    want = canonical_engine(engine)
    takes = [t for t in list_dialogue_takes(root, shot_id)
             if t.voice_hash == vhash and t.text == line.text and canonical_engine(t.engine) == want]
    return sorted(takes, key=_take_number)


def _checked(attempts: list[DialogueTake]) -> list[DialogueTake]:
    return [a for a in attempts if a.outcome == "ok" and a.verdict is not None]


def recommend_line(attempts: list[DialogueTake]) -> tuple[str | None, str, str]:
    """(take id, flag, reason): the latest passing take; else the checked take with the
    lowest wer (latest on ties), flagged for a human; else nothing usable."""
    checked = _checked(attempts)
    passing = [a for a in checked if a.verdict == "pass"]
    if passing:
        return passing[-1].take_id, "pass", ""
    if not checked:
        errors = [a.error for a in attempts if a.error]
        return None, "needs_you", f"no usable take — {errors[-1]}" if errors else "no usable take"
    # min() keeps the first of equal keys, so scanning newest-first picks the latest on ties.
    best = min(reversed(checked), key=lambda a: a.wer if a.wer is not None else float("inf"))
    return best.take_id, "needs_you", BUDGET_REASON


def _length_retake(attempts: list[DialogueTake], allowed: float,
                   max_speedup: float) -> tuple[float | None, bool]:
    """(duration target for the next take, whether the line needs splitting).

    A target applies only after a length-only failure. It is anchored to the line's natural
    length (the earliest checked take made without a target), so retakes never compress
    speech beyond `max_speedup` in total. Once a take at that target has also failed only on
    length, nothing faster is allowed: the line has to be split."""
    checked = _checked(attempts)
    if not checked or not is_length_only(checked[-1].reasons):
        return None, False
    natural = next((a.duration for a in checked
                    if a.target_duration is None and a.duration is not None), checked[-1].duration)
    target = max(allowed, natural / max_speedup)
    capped = any(a.target_duration is not None and abs(a.target_duration - target) <= _SAME_TARGET_S
                 and is_length_only(a.reasons) for a in checked)
    return target, capped


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _targets(project: Project, shot_ids: list[str] | None) -> list[Shot]:
    """Named shots, else every shot with a line that is unapproved or whose approved take is stale."""
    if shot_ids:
        return [project.shot(i) for i in shot_ids]
    return [s for s in project.shots
            if s.dialogue and (not s.approved.dialogue or dialogue_stale(project, s))]


def dialogue_stale(project: Project, shot: Shot) -> bool:
    """Whether the shot's approved dialogue take was made for another line text or voice."""
    return shot_freshness(project, shot).dialogue.state == "stale"


def _plan(project: Project, shot: Shot) -> _Job | DialogueOutcome:
    """Everything the loop needs for one shot, or the outcome that settles it up front."""
    status = line_status(project, shot)
    if status.reason is not None:
        return DialogueOutcome(shot.id, status.speaker, None, "skipped", status.reason)

    line, spec, vhash = status.line, status.spec, status.vhash
    attempts = attempts_for_line(project.root, shot.id, line, vhash, spec.engine or project.film.audio.engine)
    approved = shot.approved.dialogue
    if approved and any(a.take_id == approved and a.outcome == "ok" for a in attempts):
        return DialogueOutcome(shot.id, status.speaker, approved, "approved")
    return _Job(shot, line, spec, vhash, spec.engine or project.film.audio.engine,
                _resolved_language(spec.language, project.film.audio), attempts)


class _DeliveryHints:
    """Maps a line's delivery hint ("whispering") to the voice engine's own `instruct` words
    ("whisper"), asking the engine once per distinct hint in a run. The engine's instruct is
    a closed vocabulary, so a phrase it has no word for is never sent, only recorded."""

    def __init__(self, backend: VoiceBackend, log) -> None:
        self._backend = backend
        self._log = log
        self._cache: dict[str, tuple[list[str], list[str]]] = {}
        self._said_qwen3 = False

    def skip(self, hint: str) -> tuple[list[str], list[str]]:
        """Qwen3 has no delivery vocabulary: the hint is recorded, never sent."""
        if not self._said_qwen3:
            self._said_qwen3 = True
            self._log("delivery hints need a VoiceStudio engine — recorded only")
        return [], [hint]

    def map(self, hint: str, engine: str) -> tuple[list[str], list[str]]:
        """(instruct words to send, phrases the engine did not match). A non-fatal error
        leaves the whole hint unmatched; a fatal one propagates."""
        if hint not in self._cache:
            try:
                instruct, unmatched = self._backend.describe(hint, engine)
            except VoiceError as e:
                if e.fatal:
                    raise
                self._log(f"delivery '{hint}' could not be mapped: {e.message}")
                words, ignored = [], [hint]
            else:
                words = list(dict.fromkeys(w.strip() for w in instruct.split(",") if w.strip()))
                ignored = list(unmatched) if words or unmatched else [hint]
            if ignored:
                phrases = ", ".join(f"'{p}'" for p in ignored)
                self._log(f"delivery {phrases} not supported by this voice engine — recorded only")
            self._cache[hint] = (words, ignored)
        words, ignored = self._cache[hint]
        return list(words), list(ignored)


def _check(project: Project, backend: VoiceBackend, job: _Job, take: DialogueTake, log) -> DialogueTake:
    """Transcribe an ok take, check it, and rewrite its sidecar with the result."""
    audio = project.film.audio
    wav = dialogue_dir(project.root, take.shot_id) / take.file
    transcript = backend.transcribe(wav, job.language)
    check = check_take(
        take.text, transcript, take.duration, DROPPED_REASON in take.reasons,
        max_wer=audio.max_wer,
        allowed_speech_s=project.film.breakdown.max_shot_s - audio.tail_s,
        language=job.language,
    )
    checked = take.model_copy(update={"transcript": transcript, "wer": check.wer,
                                      "verdict": check.verdict, "reasons": check.reasons})
    write_dialogue_take(project.root, checked)
    log(f"{take.shot_id}: {take.take_id} {check.verdict}"
        + (f" ({'; '.join(check.reasons)})" if check.reasons else ""))
    return checked


def _speak(project: Project, backend: VoiceBackend, job: _Job, seed: int,
           target: float | None, hints: _DeliveryHints, log) -> DialogueTake:
    """Synthesize one take and save its WAV and unchecked sidecar (or a failed sidecar on a
    non-fatal VoiceError; a fatal one propagates with nothing written).

    A design voice's delivery hint adds the engine's matching instruct words to the voice's
    own; clone voices send no instruct."""
    audio = project.film.audio
    root, shot_id, line = project.root, job.shot.id, job.line
    instruct, applied, ignored = None, None, []
    if job.spec.source == "design" and line.delivery:
        if parse_engine(job.engine).kind == "qwen3":
            words, ignored = hints.skip(line.delivery)
        else:
            words, ignored = hints.map(line.delivery, job.engine)
        if words:
            voice = [w.strip() for w in (job.spec.instruct or "").split(",") if w.strip()]
            instruct = ", ".join(voice + [w for w in words if w not in voice])
            applied = ", ".join(words)
    take_id = next_dialogue_id(root, shot_id)
    log(f"{shot_id}: speaking {take_id} ({line.speaker_id}) …")
    base = dict(take_id=take_id, shot_id=shot_id, speaker=line.speaker_id, text=line.text,
                delivery=line.delivery, delivery_applied=applied, delivery_ignored=ignored,
                engine=job.engine, seed=seed, target_duration=target,
                voice_hash=job.vhash)
    started = time.monotonic()
    try:
        synth = backend.synthesize(
            line.text, engine=job.engine, seed=seed, language=job.language,
            effect_preset=audio.effect_preset, instruct=instruct,
            ref_audio=reference_path(root, line.speaker_id), ref_text=job.spec.ref_text,
            duration=target,
        )
    except VoiceError as e:
        if e.fatal:
            raise
        rec = DialogueTake(**base, outcome="failed", error=e.message,
                           elapsed_s=time.monotonic() - started, created=_now())
        write_dialogue_take(root, rec)
        log(f"{shot_id}: {take_id} failed: {e.message}")
        return rec
    wav_path = dialogue_dir(root, shot_id) / f"{take_id}.wav"
    save_wav(wav_path, synth.wav)
    try:
        duration = media.probe_audio(wav_path)
    except media.MediaError:
        duration = synth.duration
    rec = DialogueTake(**dict(base, seed=synth.seed if synth.seed is not None else seed),
                       outcome="ok", file=wav_path.name, duration=duration,
                       # Kept until the check, so a resumed check still knows the engine
                       # dropped part of the line (the sidecar has no field for it).
                       reasons=[DROPPED_REASON] if synth.dropped else [],
                       elapsed_s=time.monotonic() - started, created=_now())
    write_dialogue_take(root, rec)
    return rec


def _passed(job: _Job) -> bool:
    return recommend_line(job.attempts)[1] == "pass"


def _direct_line(project: Project, backend: VoiceBackend, job: _Job, seed: int | None,
                 result: DialogueResult, hints: _DeliveryHints, log) -> DialogueOutcome:
    audio = project.film.audio
    shot_id, cid = job.shot.id, job.line.speaker_id
    attempts = job.attempts

    def outcome(reason: str | None = None) -> DialogueOutcome:
        take_id, flag, default = recommend_line(attempts)
        return DialogueOutcome(shot_id, cid, take_id, flag, default if reason is None else reason)

    if _passed(job):
        return outcome()
    try:
        for i, a in enumerate(attempts):
            if a.outcome == "ok" and a.verdict is None:
                attempts[i] = _check(project, backend, job, a, log)

        allowed = project.film.breakdown.max_shot_s - audio.tail_s
        while True:
            if recommend_line(attempts)[1] == "pass":
                return outcome()
            target, split = _length_retake(attempts, allowed, audio.max_speedup)
            if split:
                return outcome(SPLIT_REASON)
            if len(attempts) >= audio.takes_per_line:
                return outcome()
            seed_i = seed + len(attempts) if seed is not None else random.getrandbits(32)
            rec = _speak(project, backend, job, seed_i, target, hints, log)
            result.takes_generated += 1
            attempts.append(rec)   # before the check, so a check error still sees it
            if rec.outcome == "failed":
                result.takes_failed += 1
                continue
            attempts[-1] = _check(project, backend, job, rec, log)
    except VoiceError as e:
        if e.fatal:
            result.stopped = e.message
            return outcome(e.message)
        # A non-fatal error here came from transcription: the take stays unchecked and is
        # checked on the next run.
        return outcome(f"could not check the take: {e.message}")


def direct_dialogue(project: Project, backend: VoiceBackend, shot_ids: list[str] | None = None,
                    seed: int | None = None, log=print) -> DialogueResult:
    """Speak, check and retake every target shot's line. Default targets are shots with a
    line and no approved dialogue take, or a stale one; named shots are processed even when approved.
    A failed pre-flight raises VoiceError before anything is generated."""
    plans = [_plan(project, shot) for shot in _targets(project, shot_ids)]
    # Pre-flight only the engines still needed: a line that already passed makes no call.
    needed = [p for p in plans if isinstance(p, _Job) and not _passed(p)]
    for engine in dict.fromkeys(p.engine for p in needed):
        backend.check(engine)
    for p in needed:   # a language Qwen3 doesn't speak is found here, not at the first take
        try:
            if parse_engine(p.engine).kind == "qwen3":
                qwen_language(p.language)
        except ValueError:
            pass
        except Fatal as e:
            raise VoiceError(str(e), fatal=True) from None

    result = DialogueResult()
    hints = _DeliveryHints(backend, log)
    for plan in plans:
        if isinstance(plan, DialogueOutcome):
            result.outcomes.append(plan)
            continue
        result.outcomes.append(_direct_line(project, backend, plan, seed, result, hints, log))
        if result.stopped:
            break
    return result
