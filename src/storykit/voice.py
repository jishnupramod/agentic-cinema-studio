"""Lines: pronunciation, speak with the speaker's approved voice, transcribe back and check, retake within a
budget, pick. Library only -- raises and returns; the CLI prints."""

from __future__ import annotations

import hashlib
import json
import random
import re
import time
from dataclasses import dataclass
from typing import Literal

from filmkit.audio.backend import VoiceBackend, VoiceError
from filmkit.audio.check import check_take, normalize_text
from filmkit.audio.check import wer as word_error_rate
from filmkit.audio.engines import parse_engine
from filmkit.audio.takes import save_wav
from filmkit.audio.voice_worker import Fatal, qwen_language
from filmkit.audio.voices import load_voice_at, reference_path_at, voice_hash_at
from filmkit.media import MediaError, probe_audio

from .cast import cast_problems, needed_cast
from .models import Beat, LineTake
from .project import StoryError, StoryProject, now

MIN_RATE, MAX_RATE, RATE_MIN_WORDS = 1.5, 4.5, 4


def spoken_form(text: str, pronounce: dict[str, str]) -> str:
    """Apply pronunciation respellings: longest keys first, whole words, case-sensitive."""
    keys = sorted((k for k in pronounce if k), key=lambda k: (-len(k), k))
    if not keys:
        return text
    pattern = r"(?<!\w)(?:" + "|".join(re.escape(k) for k in keys) + r")(?!\w)"
    return re.sub(pattern, lambda m: pronounce[m.group(0)], text)


_ORDINALS = ("first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth thirteenth "
             "fourteenth fifteenth sixteenth seventeenth eighteenth nineteenth twentieth").split()
_ROMAN_VALUE = {"I": 1, "V": 5, "X": 10}
_ROMAN_RE = re.compile(r"^X{0,2}(IX|IV|V?I{0,3})$")
# "Constantine XI", "Louis the XIV": a capitalised name followed by a Roman numeral. A lone "I" is never read
# as a numeral, so the pronoun is always left alone.
_REGNAL_RE = re.compile(r"\b([A-Z][a-z]+)\s+(?:the\s+)?([IVX]{2,5}|V|X)\b")


def _roman(numeral: str) -> int | None:
    if not _ROMAN_RE.match(numeral):
        return None
    total = 0
    for i, ch in enumerate(numeral):
        value = _ROMAN_VALUE[ch]
        nxt = _ROMAN_VALUE[numeral[i + 1]] if i + 1 < len(numeral) else 0
        total += -value if value < nxt else value
    return total if 1 <= total <= len(_ORDINALS) else None


def _regnal(text: str) -> str:
    """Spell regnal numerals the way they're said: "Constantine XI" -> "Constantine the eleventh". The
    transcriber writes numerals where the script has words (and the reverse), so both sides of the check are
    put in this one form."""
    def spell(m: re.Match) -> str:
        n = _roman(m.group(2))
        return m.group(0) if n is None else f"{m.group(1)} the {_ORDINALS[n - 1]}"
    return _REGNAL_RE.sub(spell, text)


_ONES = "zero one two three four five six seven eight nine".split()
_TEENS = "ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
_TENS = "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()
_FOUR_DIGITS_RE = re.compile(r"(?<![\d.,])\b(1\d{3}|20\d{2})\b(?![.,]\d)")


def _two_digits(n: int) -> str:
    if n < 10:
        return _ONES[n]
    if n < 20:
        return _TEENS[n - 10]
    tens, ones = divmod(n, 10)
    return _TENS[tens] + ("" if ones == 0 else f" {_ONES[ones]}")


def _said_forms(n: int) -> list[str]:
    """How a year or four-digit code is usually said: 1957 "nineteen fifty seven", 1202 "twelve oh two",
    1900 "nineteen hundred", 2005 "two thousand five" / "two thousand and five"."""
    hi, lo = divmod(n, 100)
    if n % 1000 == 0:
        return [f"{_ONES[n // 1000]} thousand"]
    if 2000 < n < 2010:
        return [f"two thousand {_ONES[lo]}", f"two thousand and {_ONES[lo]}"]
    if lo == 0:
        return [f"{_two_digits(hi)} hundred"]
    if lo < 10:
        return [f"{_two_digits(hi)} oh {_ONES[lo]}", f"{_two_digits(hi)} hundred and {_ONES[lo]}"]
    forms = [f"{_two_digits(hi)} {_two_digits(lo)}"]
    if n > 2010:
        forms += [f"two thousand {_two_digits(lo)}", f"two thousand and {_two_digits(lo)}"]
    return forms


def _number_readings(text: str) -> list[str]:
    """`text` as written, plus versions with every four-digit year or code spelled out the way it's said
    (the k-th reading uses each number's k-th form). The transcriber writes spoken years as digits, which the
    shared check would spell "one thousand nine hundred fifty seven"."""
    numbers = [int(m.group(1)) for m in _FOUR_DIGITS_RE.finditer(text)]
    if not numbers:
        return [text]
    readings = [text]
    for k in range(max(len(_said_forms(n)) for n in numbers)):
        def spell(m: re.Match, k: int = k) -> str:
            forms = _said_forms(int(m.group(1)))
            return forms[min(k, len(forms) - 1)]
        readings.append(_FOUR_DIGITS_RE.sub(spell, text))
    return readings


def line_hash(spoken: str, voice_hash: str | None, engine: str, language: str | None, effect_preset: str) -> str:
    payload = {"spoken": spoken, "voice": voice_hash, "engine": engine, "language": language,
               "effect_preset": effect_preset}
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()


def judge(spoken: str, transcript: str, duration: float | None, dropped: bool, *, max_wer: float,
          language: str | None, original: str | None = None) -> tuple[str, list[str], float, float | None]:
    """Check a take. `original` is the line as written (before pronunciation respellings): the WER is
    the better of the spoken form's and the original's against the transcript, and the speaking rate
    counts the original's words -- a respelling like "pah-lay-oh-loh-gos" is one heard word. Regnal numerals
    ("XI" / "the Eleventh") are compared in one spelled-out form, and four-digit years and codes also the way
    they're said ("1957" / "nineteen fifty-seven"); the closest reading of each side is used."""
    spoken, transcript = _regnal(spoken), _regnal(transcript)
    original = _regnal(original) if original is not None else None
    references = _number_readings(spoken)
    if original is not None and original != spoken:
        references += _number_readings(original)
    reference, heard = min(((r, t) for r in references for t in _number_readings(transcript)),
                           key=lambda pair: word_error_rate(pair[0], pair[1], language=language))
    res = check_take(reference, heard, duration, dropped, max_wer=max_wer,
                     allowed_speech_s=float("inf"), language=language)
    reasons = list(res.reasons)
    rate: float | None = None
    words = len(normalize_text(original if original is not None else spoken, language))
    if duration and words >= RATE_MIN_WORDS:
        rate = words / duration
        if rate < MIN_RATE or rate > MAX_RATE:
            reasons.append(f"speaking rate {rate:.1f} words/s is outside {MIN_RATE}–{MAX_RATE}")
    return ("pass" if not reasons else "fail"), reasons, res.wer, rate


def best_line_take(takes: list[LineTake]) -> LineTake | None:
    for verdict in ("pass", "unchecked"):
        for t in takes:
            if t.verdict == verdict:
                return t
    if not takes:
        return None
    return min(takes, key=lambda t: (t.wer is None, t.wer if t.wer is not None else 0.0, t.take_id))


@dataclass
class LineOutcome:
    beat_id: str
    line: int
    picked: str | None
    flag: Literal["ok", "needs_you", "failed", "skipped"]
    takes_made: int
    note: str = ""


def voice_problems(project: StoryProject, backend: VoiceBackend) -> list[str]:
    out: list[str] = []
    try:
        backend.check(project.story.voice.engine)
    except VoiceError as e:
        if not e.fatal:
            raise
        out.append(e.message)
    board = project.storyboard()
    if board is None:
        raise StoryError("no storyboard — run acs story board")
    out += cast_problems(project, board, sheets=False, voices=True)
    out += _language_problems(project, needed_cast(board, project.cast())[1])
    return out


def _is_qwen3(engine: str) -> bool:
    try:
        return parse_engine(engine).kind == "qwen3"
    except ValueError:
        return False


def _language_problems(project: StoryProject, voices: list[str]) -> list[str]:
    """The story's language, when a voice that speaks through Qwen3 can't say it -- found here, not at the
    first line."""
    for cid in voices:
        try:
            spec = load_voice_at(project.voice_dir(cid))
        except Exception:   # a bad voice.yaml is cast_problems' to report
            continue
        if _is_qwen3((spec.engine if spec else None) or project.story.voice.engine):
            try:
                qwen_language(project.story.voice_language())
            except Fatal as e:
                return [str(e)]
            return []
    return []


def _beat(project: StoryProject, beat_id: str) -> Beat:
    board = project.storyboard()
    if board is None:
        raise StoryError("no storyboard — run acs story board")
    beat = next((b for b in board.beats if b.id == beat_id), None)
    if beat is None:
        raise StoryError(f"no beat '{beat_id}'")
    return beat


def _set_pick(project: StoryProject, beat_id: str, n: int, take_id: str) -> None:
    def fn(b: Beat) -> None:
        b.lines[n - 1].take = take_id
    project.update_beat(beat_id, fn)


def _fresh_ok(project: StoryProject, beat_id: str, n: int, h: str) -> list[LineTake]:
    return [t for t in project.records(project.line_dir(beat_id, n), LineTake)
            if t.inputs_hash == h and t.outcome == "ok"]


def line_inputs(project: StoryProject, beat: Beat, n: int):
    """(voice spec, voice dir, engine, language, spoken text, current line hash) for line n of a beat."""
    story = project.story
    line = beat.lines[n - 1]
    vdir = project.voice_dir(line.speaker)
    try:
        spec = load_voice_at(vdir)
    except Exception as e:
        raise StoryError(str(e)) from e
    if spec is None:
        raise StoryError(f"{line.speaker}: no voice — run acs story cast {line.speaker}")
    engine = spec.engine or story.voice.engine
    language = story.voice_language()
    spoken = spoken_form(line.text, story.pronounce)
    return spec, vdir, engine, language, spoken, line_hash(spoken, voice_hash_at(vdir), engine, language,
                                                           story.voice.effect_preset)


def current_line_hash(project: StoryProject, beat: Beat, n: int) -> str:
    return line_inputs(project, beat, n)[-1]


def speak_line(project: StoryProject, backend: VoiceBackend, beat_id: str, n: int, *,
               force_new: bool = False) -> LineOutcome:
    story = project.story
    beat = _beat(project, beat_id)
    if not 1 <= n <= len(beat.lines):
        raise StoryError(f"beat '{beat_id}' has no line {n}")
    line = beat.lines[n - 1]
    spec, vdir, engine, language, spoken, h = line_inputs(project, beat, n)
    out_dir = project.line_dir(beat_id, n)
    budget = story.voice.takes_per_line

    if not force_new:
        fresh_ok = _fresh_ok(project, beat_id, n, h)
        picked = next((t for t in fresh_ok if t.take_id == line.take), None)
        if picked is not None:
            return LineOutcome(beat_id, n, picked.take_id, "skipped", 0)
        passing = next((t for t in fresh_ok if t.verdict == "pass"), None)
        if passing is not None:
            if line.take != passing.take_id:
                _set_pick(project, beat_id, n, passing.take_id)
            return LineOutcome(beat_id, n, passing.take_id, "ok", 0)

    # Budget: a run makes at most `budget` attempts (ok or failed); across runs only fresh ok takes
    # count, so takes that failed to speak never use the budget up for good.
    made = 0
    last_new: LineTake | None = None
    while True:
        if made >= (1 if force_new else budget):
            break
        if not force_new and len(_fresh_ok(project, beat_id, n, h)) >= budget:
            break
        take_id = project.next_id(out_dir, "t")
        seed = random.getrandbits(32)
        fields = dict(take_id=take_id, beat=beat_id, line=n, text_sent=spoken, engine=engine,
                      inputs_hash=h)
        t0 = time.monotonic()
        try:
            # clone from the approved reference with no instruct, as filmkit's dialogue path does
            # (storykit lines carry no delivery hints)
            synth = backend.synthesize(
                spoken, engine=engine, seed=seed, language=language, effect_preset=story.voice.effect_preset,
                instruct=None, ref_audio=reference_path_at(vdir), ref_text=spec.ref_text,
                duration=None)
        except VoiceError as e:
            if e.fatal:
                raise
            take = LineTake(outcome="failed", error=e.message, seed=seed,
                            elapsed_s=round(time.monotonic() - t0, 2), created=now(), **fields)
            project.write_record(out_dir, take, take_id)
            made += 1
            continue
        wav_path = out_dir / f"{take_id}.wav"
        save_wav(wav_path, synth.wav)
        try:
            duration: float | None = probe_audio(wav_path)
        except (MediaError, ValueError, KeyError):
            duration = synth.duration
        used_seed = synth.seed if synth.seed is not None else seed
        base = dict(fields, file=wav_path.name, seed=used_seed, duration=duration)
        try:
            transcript = backend.transcribe(wav_path, language)
        except VoiceError as e:
            base["elapsed_s"] = round(time.monotonic() - t0, 2)
            if e.fatal:
                project.write_record(out_dir, LineTake(outcome="ok", verdict="unchecked", created=now(),
                                                       **base), take_id)
                raise
            take = LineTake(outcome="failed", error=e.message, created=now(), **base)
            project.write_record(out_dir, take, take_id)
            made += 1
            continue
        base["elapsed_s"] = round(time.monotonic() - t0, 2)
        try:
            verdict, reasons, wer, rate = judge(spoken, transcript, duration, synth.dropped,
                                                max_wer=story.voice.max_wer, language=language,
                                                original=line.text)
        except Exception:
            project.write_record(out_dir, LineTake(outcome="ok", verdict="unchecked", transcript=transcript,
                                                   created=now(), **base), take_id)
            raise
        take = LineTake(outcome="ok", verdict=verdict, reasons=reasons, transcript=transcript, wer=wer,
                        rate=rate, created=now(), **base)
        project.write_record(out_dir, take, take_id)
        made += 1
        last_new = take
        if take.verdict != "fail":
            break

    if force_new:
        current = line.take
        if last_new is None:
            return LineOutcome(beat_id, n, current, "failed", made, "the voice backend failed")
        if last_new.verdict != "fail":
            _set_pick(project, beat_id, n, last_new.take_id)
            return LineOutcome(beat_id, n, last_new.take_id, "ok", made)
        return LineOutcome(beat_id, n, current, "needs_you", made, "; ".join(last_new.reasons))

    best = best_line_take(_fresh_ok(project, beat_id, n, h))
    if best is None:
        return LineOutcome(beat_id, n, line.take, "failed", made, "every take failed")
    if line.take != best.take_id:
        _set_pick(project, beat_id, n, best.take_id)
    if best.verdict in ("pass", "unchecked"):
        return LineOutcome(beat_id, n, best.take_id, "ok", made)
    return LineOutcome(beat_id, n, best.take_id, "needs_you", made, "; ".join(best.reasons))


def run_voice(project: StoryProject, backend: VoiceBackend,
              beat_ids: list[str] | None = None) -> list[LineOutcome]:
    board = project.storyboard()
    if board is None:
        raise StoryError("no storyboard — run acs story board")
    known = {b.id: b for b in board.beats}
    if beat_ids:
        for bid in beat_ids:
            if bid not in known:
                raise StoryError(f"no beat '{bid}'")
        ids = list(beat_ids)
    else:
        ids = [b.id for b in board.beats]
    out: list[LineOutcome] = []
    for bid in ids:
        for n in range(1, len(known[bid].lines) + 1):
            out.append(speak_line(project, backend, bid, n))
    return out


def pick_line(project: StoryProject, beat_id: str, n: int, take_id: str) -> None:
    beat = _beat(project, beat_id)
    if not 1 <= n <= len(beat.lines):
        raise StoryError(f"beat '{beat_id}' has no line {n}")
    take = next((t for t in project.records(project.line_dir(beat_id, n), LineTake)
                 if t.take_id == take_id), None)
    if take is None:
        raise StoryError(f"beat '{beat_id}' line {n} has no take '{take_id}'")
    if take.outcome != "ok" or not take.file:
        raise StoryError(f"take '{take_id}' failed to speak; it cannot be picked")
    _set_pick(project, beat_id, n, take_id)
