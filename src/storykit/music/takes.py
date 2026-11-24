"""Music candidates: generate, prepare, check, rank, pick; own files; staleness.
Library only -- raises and returns; the CLI prints."""

from __future__ import annotations

import hashlib
import json
import math
import random
import re
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from filmkit.audio.backend import VoiceBackend, VoiceError
from filmkit.backends import BackendError
from filmkit.models import _Strict
from filmkit.media import MediaError
from filmkit.project import atomic_write_text
from pydantic import Field

from ..models import MusicConfig
from ..project import StoryError, StoryProject, now
from ..render.encode import RATE, _ffmpeg, _ffmpeg_stderr
from ..timeline import build_timeline
from .backend import MusicBackend, MusicJob
from .plan import CueSpan, MusicCue, bed_need, covers, cue_spans, load_picks, load_plan, set_pick
from .prep import (duration_of, find_gaps, join_halves, level_bed, loop_to, loudness_range, to_check_wav,
                   trim_silence)


LEGACY_BED_LUFS = -24.0  # takes made before the level was recorded were levelled at the old default


class MusicTake(_Strict):
    take_id: str = Field(pattern=r"^m\d{3,}$")
    cue: str
    outcome: Literal["ok", "failed"] = "ok"
    error: str | None = None
    file: str | None = None
    bed: str | None = None
    tags: str
    bpm: int
    key: str
    template: str
    seed: int
    requested_s: float
    prepared_s: float | None = None
    inputs_hash: str
    transcript_words: int | None = None
    gaps: list[tuple[float, float]] = Field(default_factory=list)
    lra: float | None = None
    bed_lufs: float | None = None  # the level `bed` was made at; None means LEGACY_BED_LUFS
    verdict: Literal["pass", "fail", "unchecked"] = "unchecked"
    reasons: list[str] = Field(default_factory=list)
    elapsed_s: float | None = None
    created: str


@dataclass
class MusicOutcome:
    cue: str
    made: int
    candidates: list[str]
    state: str
    note: str = ""


def cue_dir(project: StoryProject, cue_id: str) -> Path:
    return project.root / "music" / cue_id


def own_file(project: StoryProject, cue_id: str) -> Path | None:
    d = cue_dir(project, cue_id)
    if not d.is_dir():
        return None
    for p in sorted(d.glob("own.*")):
        if p.is_file() and p.name.count(".") == 1 and p.suffix.lower() not in (".json", ".yaml", ".tmp"):
            return p
    return None


def _own_bed(project: StoryProject, cue_id: str) -> Path:
    return cue_dir(project, cue_id) / "own.bed.wav"


def own_info(project: StoryProject, cue_id: str) -> dict | None:
    path = cue_dir(project, cue_id) / "own.bed.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _same_level(a: float, b: float) -> bool:
    return abs(a - b) < 1e-6


def _source_stamp(src: Path) -> dict:
    """What identifies the user's file: name, size and modification time to the nanosecond. A replaced file can
    keep an older date (copying in Finder does), so freshness compares these for equality, never by age."""
    st = src.stat()
    return {"source": src.name, "size": st.st_size, "mtime_ns": st.st_mtime_ns}


def music_hash(cue: MusicCue, template: str) -> str:
    payload = {"tags": cue.tags, "bpm": cue.bpm, "key": cue.key, "template": template}
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()


def requested_length(span: CueSpan, cfg: MusicConfig) -> float:
    return max(cfg.min_gen_s, bed_need(span) + cfg.margin_s)


def quiet_point(path: Path, around: float, window: float) -> float:
    """Centre of the quietest 3 s short-term loudness reading within +-window of `around` (ties: nearest
    `around`). Readings before 3 s are still warming up and are ignored."""
    err = _ffmpeg_stderr(["-i", str(path), "-af", "ebur128", "-f", "null", "-"])
    best: tuple[float, float, float] | None = None
    for t, s in re.findall(r"t:\s*([\d.]+)\s+TARGET:\S+\s+LUFS\s+M:\s*\S+\s+S:\s*(-?[\d.]+)", err):
        t, s = float(t), round(float(s), 1)
        if t < 3 or abs(t - around) > window:
            continue
        key = (s, abs(t - around), t)
        if best is None or key < best:
            best = key
    return best[2] - 1.5 if best else around


def _cut(src: Path, dst: Path, seconds: float) -> None:
    _ffmpeg(["-i", str(src), "-t", f"{seconds:.3f}", "-ar", str(RATE), "-ac", "2", "-c:a", "pcm_s16le", str(dst)])


def _generate_raw(backend: MusicBackend, cue: MusicCue, template: str, directory: Path, stem: str,
                  seed: int, requested: float, cfg: MusicConfig) -> Path:
    def job(seconds: float, s: int, out: Path, name: str) -> MusicJob:
        return MusicJob(tags=cue.tags, bpm=cue.bpm, key=cue.key, seconds=seconds, seed=s, out_dir=out, stem=name)

    if requested <= cfg.max_gen_s:
        return Path(backend.generate(job(requested, seed, directory, stem), template))
    half = math.ceil(requested / 2) + 30
    with tempfile.TemporaryDirectory(prefix=".parts-", dir=directory) as d:
        parts = Path(d)
        first = Path(backend.generate(job(half, seed, parts, "a"), template))
        second = Path(backend.generate(job(half, (seed + 1) % 2**32, parts, "b"), template))
        # Generated halves stop early; cut inside the music, not the silent tail.
        body, body2 = parts / "a.trim.wav", parts / "b.trim.wav"
        body_s = trim_silence(first, body, silence_db=cfg.silence_db)
        body2_s = trim_silence(second, body2, silence_db=cfg.silence_db)
        # Never cut so early that the joined result (cut + second - 4 s crossfade) falls short of `requested`.
        cut_min = min(max(3.0, requested - body2_s + 4.0), max(3.0, body_s - 1.0))
        cut_at = max(quiet_point(body, around=body_s - 20, window=20), cut_min)
        cut = parts / "a.cut.wav"
        _cut(body, cut, min(cut_at, body_s))
        out = directory / f"{stem}.wav"
        join_halves(cut, body2, out, crossfade_s=4.0)
        return out


def generate_candidate(project: StoryProject, backend: MusicBackend, voice: VoiceBackend, cue: MusicCue,
                       span: CueSpan) -> MusicTake:
    cfg = project.story.music
    d = cue_dir(project, cue.id)
    d.mkdir(parents=True, exist_ok=True)
    take_id = project.next_id(d, "m")
    seed = random.getrandbits(32)
    requested = requested_length(span, cfg)
    fields = dict(take_id=take_id, cue=cue.id, tags=cue.tags, bpm=cue.bpm, key=cue.key, template=cfg.template,
                  seed=seed, requested_s=requested, inputs_hash=music_hash(cue, cfg.template))

    def failed(error: str, t0: float, file: str | None = None) -> MusicTake:
        take = MusicTake(outcome="failed", error=error, file=file, elapsed_s=round(time.monotonic() - t0, 2),
                         created=now(), **fields)
        project.write_record(d, take, take_id)
        return take

    t0 = time.monotonic()
    try:
        raw = _generate_raw(backend, cue, cfg.template, d, take_id, seed, requested, cfg)
    except (BackendError, MediaError) as e:
        return failed(str(e), t0)
    trim, bed = d / f"{take_id}.trim.wav", d / f"{take_id}.bed.wav"
    try:
        prepared = trim_silence(raw, trim, silence_db=cfg.silence_db)
        played = bed_need(span)  # only gaps in the part the mix plays count
        gaps = [(a, min(b, played)) for a, b in find_gaps(trim, silence_db=cfg.silence_db, min_s=cfg.gap_s)
                if a < played]
        lra = loudness_range(trim)
        level_bed(trim, bed, bed_lufs=cfg.bed_lufs)
    except MediaError as e:
        return failed(str(e), t0, raw.name)

    reasons: list[str] = []
    words: int | None = None
    unchecked = False
    fatal: VoiceError | None = None
    with tempfile.TemporaryDirectory(prefix=".check-", dir=d) as tmp:
        wav = Path(tmp) / "check.wav"
        try:
            to_check_wav(bed, wav)
            words = len(voice.transcribe(wav, "en").split())
        except (VoiceError, MediaError) as e:
            unchecked = True
            reasons.append(f"could not check: {e}")
            if isinstance(e, VoiceError) and e.fatal:
                fatal = e
    hard: list[str] = []
    if words is not None and words > cfg.max_vocal_words:
        hard.append(f"{words} words heard")
    hard += [f"gap {a:.1f}–{b:.1f} s" for a, b in gaps]
    if not covers(prepared, span):
        hard.append(f"too short ({prepared:.1f} s < {bed_need(span):.1f} s)")
    verdict = "fail" if hard else ("unchecked" if unchecked else "pass")
    take = MusicTake(outcome="ok", file=raw.name, bed=bed.name, prepared_s=round(prepared, 3),
                     transcript_words=words, gaps=gaps, lra=lra, bed_lufs=cfg.bed_lufs, verdict=verdict,
                     reasons=hard + reasons, elapsed_s=round(time.monotonic() - t0, 2), created=now(), **fields)
    project.write_record(d, take, take_id)
    if fatal is not None:
        raise fatal
    return take


def _takes(project: StoryProject, cue_id: str) -> list[MusicTake]:
    return project.records(cue_dir(project, cue_id), MusicTake)


def _fits(take: MusicTake, span: CueSpan | None) -> bool:
    return span is None or covers(take.prepared_s, span)


def candidates(project: StoryProject, cue: MusicCue, template: str,
               span: CueSpan | None = None) -> list[MusicTake]:
    """Ok takes with the current hash; with `span`, only those long enough for what the mix plays of it."""
    h = music_hash(cue, template)
    return [t for t in _takes(project, cue.id)
            if t.outcome == "ok" and t.inputs_hash == h and _fits(t, span)]


def rank(takes: list[MusicTake]) -> tuple[MusicTake, str] | None:
    if not takes:
        return None
    order = {"pass": 0, "unchecked": 1, "fail": 2}
    best = min(takes, key=lambda t: (order[t.verdict], t.lra is None, t.lra or 0.0, int(t.take_id[1:])))
    lra = f", LRA {best.lra:.1f} LU" if best.lra is not None else ""
    if best.verdict == "pass":
        return best, f"passed{lra}"
    if best.verdict == "unchecked":
        return best, f"not checked{lra}"
    return best, f"failed: {'; '.join(best.reasons)}{lra}"


def cue_state(project: StoryProject, cue: MusicCue, span: CueSpan, template: str) -> str:
    if own_file(project, cue.id) is not None:
        return "own"
    pick = load_picks(project).get(cue.id)
    if pick is None:
        return "none"
    take = next((t for t in _takes(project, cue.id) if t.take_id == pick), None)
    if (take is None or take.outcome != "ok" or take.inputs_hash != music_hash(cue, template)
            or not _fits(take, span)):
        return "stale"
    return "needs_you" if take.verdict == "fail" else "fresh"


def _prepare_own(project: StoryProject, cue_id: str, src: Path, span: CueSpan, cfg: MusicConfig) -> Path:
    bed = _own_bed(project, cue_id)
    need = bed_need(span)
    stamp = _source_stamp(src)
    try:
        with tempfile.TemporaryDirectory(prefix=".own-", dir=bed.parent) as tmp:
            trim, lvl = Path(tmp) / "trim.wav", Path(tmp) / "lvl.wav"
            length = trim_silence(src, trim, silence_db=cfg.silence_db)
            looped = not covers(length, span)
            if looped:
                level_bed(trim, lvl, bed_lufs=cfg.bed_lufs)
                loop_to(lvl, bed, length_s=need)
            else:
                level_bed(trim, bed, bed_lufs=cfg.bed_lufs)
    except MediaError as e:
        raise StoryError(f"cannot use {src}: {e}") from e
    atomic_write_text(bed.with_name("own.bed.json"),
                      json.dumps({**stamp, "bed_lufs": cfg.bed_lufs, "looped": looped}))
    return bed


def _own_fresh(bed: Path, info: dict | None, src: Path, span: CueSpan, cfg: MusicConfig) -> bool:
    if not bed.is_file() or info is None:
        return False
    if any(info.get(k) != v for k, v in _source_stamp(src).items()):
        return False
    level = info.get("bed_lufs")
    if not isinstance(level, (int, float)) or not _same_level(level, cfg.bed_lufs):
        return False
    try:
        return covers(duration_of(bed), span)
    except MediaError:
        return False


def _bed_at_level(d: Path, take: MusicTake, bed_lufs: float) -> Path | None:
    """The take's bed made at `bed_lufs`. A take made at another level is levelled again from its kept
    mNNN.trim.wav (or, for a take without one, from its bed) into a cache file named by level, such as
    m001.bed-20.0.wav; the take's own files and record are never touched."""
    bed = d / take.bed
    made_at = take.bed_lufs if take.bed_lufs is not None else LEGACY_BED_LUFS
    if _same_level(made_at, bed_lufs):
        return bed if bed.is_file() else None
    out = d / f"{take.take_id}.bed{bed_lufs:.1f}.wav"
    if out.is_file():
        return out
    src = d / f"{take.take_id}.trim.wav"
    if not src.is_file():
        src = bed  # level_bed measures its input afresh, so re-levelling the bed itself is sound
    if not src.is_file():
        return None
    try:
        level_bed(src, out, bed_lufs=bed_lufs)
    except MediaError as e:
        raise StoryError(f"cannot level {src} to {bed_lufs:g} LUFS: {e}") from e
    return out


def cue_audio(project: StoryProject, cue_id: str, span: CueSpan, cfg: MusicConfig) -> Path | None:
    """The bed to play for this cue, levelled at the current `cfg.bed_lufs`: the user's own file (prepared again
    when it, the level or the span changes) or the picked take's; None when the pick is missing or stale."""
    src = own_file(project, cue_id)
    if src is not None:
        bed = _own_bed(project, cue_id)
        fresh = _own_fresh(bed, own_info(project, cue_id), src, span, cfg)
        return bed if fresh else _prepare_own(project, cue_id, src, span, cfg)
    pick = load_picks(project).get(cue_id)
    take = next((t for t in _takes(project, cue_id) if t.take_id == pick), None)
    if take is None or take.outcome != "ok" or not take.bed or not _fits(take, span):
        return None
    plan = load_plan(project)
    cue = next((c for c in plan.cues if c.id == cue_id), None) if plan else None
    if cue is not None and take.inputs_hash != music_hash(cue, cfg.template):
        return None
    return _bed_at_level(cue_dir(project, cue_id), take, cfg.bed_lufs)


def music_problems(project: StoryProject, backend: MusicBackend, voice: VoiceBackend,
                   cfg: MusicConfig) -> list[str]:
    out = list(backend.check(cfg.template))
    try:
        voice.check(project.story.voice.engine)
    except VoiceError as e:
        if e.fatal:
            out.append(e.message)
    return out


def run_music(project: StoryProject, backend: MusicBackend, voice: VoiceBackend, *,
              cue_ids: list[str] | None = None, force_new: bool = False,
              attempts_max: int | None = None) -> list[MusicOutcome]:
    cfg = project.story.music
    plan = load_plan(project)
    if plan is None:
        raise StoryError("no music.yaml — run acs story music, which drafts it")
    spans = {s.id: s for s in cue_spans(build_timeline(project, allow_missing=True))}
    cues = {c.id: c for c in plan.cues}
    for cid in cue_ids or []:
        if cid not in cues:
            raise StoryError(f"no music cue '{cid}'")
    outcomes: list[MusicOutcome] = []
    for cid in (cue_ids or [c.id for c in plan.cues]):
        cue, span = cues[cid], spans.get(cid)
        if span is None:
            outcomes.append(MusicOutcome(cid, 0, [], "none", "no chapter for this cue"))
            continue
        state = cue_state(project, cue, span, cfg.template)
        if state == "own" or (state not in ("none", "stale") and not force_new):
            outcomes.append(MusicOutcome(cid, 0, [t.take_id for t in candidates(project, cue, cfg.template, span)], state))
            continue
        made = attempts = 0
        errors: list[str] = []
        # A run makes at most `candidates` attempts; across runs only ok takes with the current hash count.
        while attempts < (attempts_max or cfg.candidates) and (force_new or len(candidates(project, cue, cfg.template, span)) < cfg.candidates):
            take = generate_candidate(project, backend, voice, cue, span)
            attempts += 1
            if take.outcome == "ok":
                made += 1
            else:
                errors.append(take.error or "failed")
        note = f"{len(errors)} failed: {errors[-1]}" if errors else ""
        outcomes.append(MusicOutcome(cid, made, [t.take_id for t in candidates(project, cue, cfg.template, span)],
                                     cue_state(project, cue, span, cfg.template), note))
    return outcomes


def approve_music(project: StoryProject, cue_id: str, take_id: str, *, force: bool = False) -> None:
    take = next((t for t in _takes(project, cue_id) if t.take_id == take_id), None)
    if take is None:
        raise StoryError(f"cue '{cue_id}' has no music take '{take_id}'")
    if take.outcome != "ok" or not take.bed:
        raise StoryError(f"take '{take_id}' failed to generate; it cannot be picked")
    if take.verdict == "fail" and not force:
        raise ValueError(f"take '{take_id}' failed its checks: {'; '.join(take.reasons)}")
    if not force:
        try:
            span = next((x for x in cue_spans(build_timeline(project, allow_missing=True)) if x.id == cue_id), None)
        except StoryError:
            span = None
        if span is not None and not _fits(take, span):
            raise ValueError(f"take '{take_id}' is too short for this cue now ({take.prepared_s} s < "
                             f"{bed_need(span):.1f} s); pass force to use it anyway")
    set_pick(project, cue_id, take_id)
