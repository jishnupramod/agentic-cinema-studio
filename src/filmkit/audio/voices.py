"""Character voices: VoiceSpec (voice.yaml), auditions, approving an audition, clones, the
voice hash."""

from __future__ import annotations

import hashlib
import os
import random
import re
import shutil
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Callable, Literal

import yaml
from pydantic import Field, ValidationError

from .. import media
from ..errors import plain_validation
from ..models import AudioConfig, Film, _Strict
from ..project import Project, ProjectError, atomic_write_text
from .backend import VoiceError
from .check import WORDS_REASON_PREFIX, check_take, word_changes
from .lines import LineProblem, shot_line
from .takes import save_wav

if TYPE_CHECKING:
    from .backend import VoiceBackend

_AUDITION_NUM_RE = re.compile(r"^a(\d{3,})")
_AUDITION_SIDECAR_RE = re.compile(r"^a\d{3,}\.json$")
# Length does not matter for an audition -- only the check_take call needs a slot to
# compare a duration against, so give it one nothing can exceed.
_AUDITION_ALLOWED_SPEECH_S = float("inf")


@dataclass(frozen=True)
class VoiceHints:
    """Wording for the messages that name a command, so another tool can name its own."""
    draft: str = "run voices draft or write voice.yaml"
    approve: str = "voices approve"


class VoiceSpec(_Strict):
    description: str = ""
    instruct: str = ""
    source: Literal["design", "clone"] = "design"
    engine: str | None = None
    language: str | None = None
    seed: int | None = None
    ref_text: str = ""
    approved: str | None = None


class AuditionRecord(_Strict):
    audition_id: str = Field(pattern=r"^a\d{3,}$")
    text: str
    instruct: str
    seed: int | None
    engine: str
    file: str
    duration: float | None
    created: str
    transcript: str | None = None
    wer: float | None = None
    verdict: Literal["pass", "fail"] | None = None
    reasons: list[str] = []


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def voice_dir(root: Path, cid: str) -> Path:
    return Path(root) / "bible/characters" / cid / "voice"


def _voice_yaml_path(root: Path, cid: str) -> Path:
    return voice_dir(root, cid) / "voice.yaml"


def reference_path(root: Path, cid: str) -> Path:
    return reference_path_at(voice_dir(root, cid))


def reference_path_at(vdir: Path) -> Path:
    return Path(vdir) / "reference.wav"


def _auditions_dir(root: Path, cid: str) -> Path:
    return voice_dir(root, cid) / "auditions"


def _require_character(root: Path, cid: str) -> None:
    """Defence in depth against a mistyped character id: `bible/characters/<cid>/
    character.yaml` must exist before we create anything under its `voice/` folder.
    The CLI already refuses an unknown id before calling in here, but any other caller
    gets the same guarantee -- no directory is ever created for a character that isn't
    actually in the project."""
    if not (Path(root) / "bible/characters" / cid / "character.yaml").exists():
        raise ValueError(f"'{cid}' is not a character in this project")


def load_voice(root: Path, cid: str) -> VoiceSpec | None:
    return load_voice_at(voice_dir(root, cid))


def load_voice_at(vdir: Path) -> VoiceSpec | None:
    yaml_path = Path(vdir) / "voice.yaml"
    if yaml_path.exists():
        try:
            data = yaml.safe_load(yaml_path.read_text()) or {}
        except yaml.YAMLError as e:
            raise ProjectError(f"invalid YAML in {yaml_path}: {e}") from e
        try:
            return VoiceSpec.model_validate(data)
        except ValidationError as e:
            raise ProjectError(plain_validation(e, yaml_path)) from e
    if reference_path_at(vdir).exists():
        return VoiceSpec(source="clone")
    return None


def save_voice(root: Path, cid: str, spec: VoiceSpec) -> None:
    save_voice_at(voice_dir(root, cid), spec)


def save_voice_at(vdir: Path, spec: VoiceSpec) -> None:
    path = Path(vdir) / "voice.yaml"
    atomic_write_text(path, yaml.safe_dump(spec.model_dump(mode="json"), sort_keys=False))


def revoice_at(vdir: Path, stamp: str) -> bool:
    """Set a designed voice aside so it can be designed again (by another engine). The auditions and
    reference.wav move into `voice.prev-<stamp>` beside the voice folder, with a copy of voice.yaml;
    the spec keeps its description, language and source and drops everything the old engine produced.
    A recorded (clone) voice stays where it is -- only its engine is cleared. True when something was
    set aside; False when there is no voice.yaml."""
    vdir = Path(vdir)
    if not (vdir / "voice.yaml").exists():
        return False
    spec = load_voice_at(vdir)
    if spec.source == "clone":
        save_voice_at(vdir, spec.model_copy(update={"engine": None}))
        return False
    blank = spec.model_copy(update={"instruct": "", "seed": None, "ref_text": "", "approved": None,
                                    "engine": None})
    moving = [n for n in ("auditions", "reference.wav") if (vdir / n).exists()]
    if not moving:   # already blank (a repeat re-voice): nothing to keep, so no empty folder
        save_voice_at(vdir, blank)
        return False
    prev = vdir.parent / f"voice.prev-{stamp}"
    n = 1
    while prev.exists():   # the same second twice: never move into an earlier set-aside
        n += 1
        prev = vdir.parent / f"voice.prev-{stamp}-{n}"
    prev.mkdir(parents=True)
    for name in moving:
        shutil.move(str(vdir / name), str(prev / name))
    shutil.copy2(vdir / "voice.yaml", prev / "voice.yaml")
    save_voice_at(vdir, blank)
    return True


def write_voice_if_absent(root: Path, cid: str, spec: VoiceSpec) -> bool:
    return write_voice_if_absent_at(voice_dir(root, cid), spec)


def write_voice_if_absent_at(vdir: Path, spec: VoiceSpec) -> bool:
    if (Path(vdir) / "voice.yaml").exists():
        return False
    save_voice_at(vdir, spec)
    return True


def voice_hash(root: Path, cid: str) -> str | None:
    return voice_hash_at(voice_dir(root, cid))


def voice_hash_at(vdir: Path) -> str | None:
    path = reference_path_at(vdir)
    if not path.exists():
        return None
    return hashlib.sha256(path.read_bytes()).hexdigest()


def voice_ready(root: Path, cid: str) -> str | None:
    spec = load_voice(root, cid)
    if spec is None:
        return "no voice — run voices draft/audition"
    if spec.source == "clone":
        if not spec.ref_text:
            return "clone needs ref_text — run voices transcribe"
        return None
    if not spec.approved:
        return "voice not approved — run voices approve"
    return None


def next_audition_id(root: Path, cid: str) -> str:
    return next_audition_id_at(voice_dir(root, cid))


def next_audition_id_at(vdir: Path) -> str:
    d = Path(vdir) / "auditions"
    max_n = 0
    if d.is_dir():
        for f in d.iterdir():
            if not f.is_file() or f.name[0] != "a":
                continue
            m = _AUDITION_NUM_RE.match(f.name)
            if m:
                max_n = max(max_n, int(m.group(1)))
    return f"a{max_n + 1:03d}"


def list_auditions(root: Path, cid: str) -> list[AuditionRecord]:
    return list_auditions_at(voice_dir(root, cid))


def list_auditions_at(vdir: Path) -> list[AuditionRecord]:
    d = Path(vdir) / "auditions"
    if not d.is_dir():
        return []
    files = sorted(f for f in d.glob("a*.json") if _AUDITION_SIDECAR_RE.match(f.name))
    return [_word_checked(AuditionRecord.model_validate_json(f.read_text())) for f in files]


def _word_checked(record: AuditionRecord) -> AuditionRecord:
    """An audition saved as a pass before auditions had to say every word of their text is read back as failed
    when its transcript drops or adds words: approving it would make its text the clone's ref_text for audio
    that says something else."""
    if record.verdict != "pass" or record.transcript is None:
        return record
    changes = word_changes(record.text, record.transcript)
    if not changes:
        return record
    return record.model_copy(update={"verdict": "fail",
                                     "reasons": [*record.reasons, WORDS_REASON_PREFIX + "; ".join(changes)]})


def _resolved_language(spec_language: str | None, audio: AudioConfig) -> str | None:
    setting = spec_language or audio.language
    return None if setting == "auto" else setting


def audition(root: Path, cid: str, backend: "VoiceBackend", film: Film, *, count: int, line: str,
             seed: int | None = None) -> tuple[list[AuditionRecord], list[str]]:
    _require_character(root, cid)
    return audition_at(voice_dir(root, cid), cid, backend, film.audio, count=count, line=line, seed=seed)


def audition_at(vdir: Path, name: str, backend: "VoiceBackend", audio: AudioConfig, *, count: int,
                line: str, seed: int | None = None,
                hints: VoiceHints = VoiceHints()) -> tuple[list[AuditionRecord], list[str]]:
    vdir = Path(vdir)
    spec = load_voice_at(vdir) or VoiceSpec()
    if spec.source != "design":
        raise ValueError(f"'{name}' is a cloned voice; nothing to audition")
    if not spec.description.strip() and not spec.instruct.strip():
        raise ValueError(f"no voice description for {name} — {hints.draft}")

    engine = spec.engine or audio.engine
    unmatched: list[str] = []
    if not spec.instruct:
        instruct, unmatched = backend.describe(spec.description, engine)
        spec.instruct = instruct
        save_voice_at(vdir, spec)

    language = _resolved_language(spec.language, audio)
    d = vdir / "auditions"
    d.mkdir(parents=True, exist_ok=True)

    records: list[AuditionRecord] = []
    for i in range(count):
        candidate_seed = (seed + i) if seed is not None else random.getrandbits(32)
        synth = backend.synthesize(
            line, engine=engine, seed=candidate_seed, language=language,
            effect_preset=audio.effect_preset, instruct=spec.instruct,
        )
        audition_id = next_audition_id_at(vdir)
        wav_path = d / f"{audition_id}.wav"
        save_wav(wav_path, synth.wav)
        try:
            duration = media.probe_audio(wav_path)
        except media.MediaError:
            duration = synth.duration

        transcript: str | None = None
        wer: float | None = None
        verdict: Literal["pass", "fail"] | None = None
        reasons: list[str] = []
        try:
            transcript = backend.transcribe(wav_path, language)
        except VoiceError as e:
            if e.fatal:
                raise
            reasons = [f"could not check: {e.message}"]
        else:
            result = check_take(
                line, transcript, duration, synth.dropped,
                max_wer=audio.max_wer, allowed_speech_s=_AUDITION_ALLOWED_SPEECH_S,
                language=language, exact=True,   # its text becomes the clone's ref_text
            )
            wer, verdict, reasons = result.wer, result.verdict, result.reasons

        record = AuditionRecord(
            audition_id=audition_id, text=line, instruct=spec.instruct,
            seed=synth.seed if synth.seed is not None else candidate_seed,
            engine=engine, file=wav_path.name, duration=duration, created=_now(),
            transcript=transcript, wer=wer, verdict=verdict, reasons=reasons,
        )
        atomic_write_text(d / f"{audition_id}.json", record.model_dump_json(indent=2))
        records.append(record)

    return records, unmatched


def approve_audition(root: Path, cid: str, audition_id: str, *,
                     replace_reference: bool = False, force: bool = False) -> VoiceSpec:
    _require_character(root, cid)
    return approve_audition_at(voice_dir(root, cid), cid, audition_id,
                               replace_reference=replace_reference, force=force,
                               _save=lambda spec: save_voice(root, cid, spec))


def approve_audition_at(vdir: Path, name: str, audition_id: str, *, replace_reference: bool = False,
                        force: bool = False, hints: VoiceHints = VoiceHints(),
                        _save: Callable[[VoiceSpec], None] | None = None) -> VoiceSpec:
    """Copy an audition to the character's reference.wav and record it as approved.

    reference.wav may be the filmmaker's own recording, so it is only replaced when it is
    absent, already holds this audition's audio, or holds the previously approved audition
    (`auditions/<spec.approved>.wav`) -- anything else needs `replace_reference=True`. A
    clone voice (`source: clone`) is never replaced at all.

    An audition whose check came back "fail" (buzz, not speech, or a recording that drops or adds
    words, so its text would not match the clone's audio) is refused unless `force=True`; one
    that was never checked (verdict is None, e.g. an older audition) is
    allowed through -- unchecked is not the same as failed."""
    vdir = Path(vdir)
    spec = load_voice_at(vdir) or VoiceSpec()
    if spec.source == "clone":
        raise ValueError(
            f"{name} uses your own recording — set source: design in voice.yaml to audition instead")
    record = next((r for r in list_auditions_at(vdir) if r.audition_id == audition_id), None)
    if record is None:
        raise ValueError(f"'{name}' has no audition '{audition_id}'")
    if record.verdict == "fail" and not force:
        raise ValueError(
            f"{audition_id} did not pass its check ({'; '.join(record.reasons)}) — "
            f"listen to it; approve anyway with --force")

    data = (vdir / "auditions" / record.file).read_bytes()
    ref_path = reference_path_at(vdir)
    if not replace_reference and not _reference_replaceable(vdir, spec, data):
        raise ValueError(
            f"{ref_path} is not an approved audition (it may be your own recording) — "
            f"to replace it anyway: {hints.approve} {name} {audition_id} --replace-reference")

    spec.seed = record.seed
    spec.ref_text = record.text
    spec.approved = audition_id
    spec.source = "design"

    # Write the new reference to a temp path and replace the live reference.wav *before*
    # saving the spec, so we fail closed: if save_voice raises, reference.wav already holds
    # the approved audio while voice.yaml still says the old (or no) approval, and
    # voice_ready() correctly reports "not approved" rather than "ready" for a reference that
    # was never written. The reverse order (spec first) could leave voice_ready() claiming
    # "ready" after a crash between the two writes, for a reference.wav that doesn't exist.
    ref_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = ref_path.with_name(ref_path.name + ".tmp")
    tmp_path.write_bytes(data)
    try:
        os.replace(tmp_path, ref_path)
    except OSError:
        tmp_path.unlink(missing_ok=True)
        raise
    (_save or (lambda sp: save_voice_at(vdir, sp)))(spec)
    return spec


def _reference_replaceable(vdir: Path, spec: VoiceSpec, new_audio: bytes) -> bool:
    """Whether reference.wav can be replaced without losing anything: it is absent, already
    holds `new_audio` (re-approving after an interrupted approve), or is byte-identical to the
    previously approved audition, which stays in `auditions/`."""
    ref_path = reference_path_at(vdir)
    if not ref_path.exists():
        return True
    current = ref_path.read_bytes()
    if current == new_audio:
        return True
    if spec.approved is None:
        return False
    previous = Path(vdir) / "auditions" / f"{spec.approved}.wav"
    return previous.is_file() and previous.read_bytes() == current


def lines_by_speaker(project: Project) -> dict[str, list[str]]:
    """Every shot's parseable dialogue line, grouped by resolved speaker id, in shot order.
    A shot with no dialogue, or a line that fails to parse or resolve to a character, contributes
    nothing (the same rule `direct_dialogue` uses to skip a shot)."""
    grouped: dict[str, list[str]] = {}
    for shot in project.shots:
        try:
            line = shot_line(project, shot)
        except LineProblem:
            continue
        if line is None:
            continue
        grouped.setdefault(line.speaker_id, []).append(line.text)
    return grouped


def draft_voices(project: Project, drafts: dict[str, str]) -> list[str]:
    """Write `VoiceSpec(description=...)` for each id in `drafts`, skipping any that already
    have a `voice.yaml` (drafting never overwrites a filmmaker's edits or an approved voice).
    Returns the ids actually written, in `drafts`' order."""
    written: list[str] = []
    for cid, description in drafts.items():
        if write_voice_if_absent(project.root, cid, VoiceSpec(description=description)):
            written.append(cid)
    return written


def transcribe_reference(root: Path, cid: str, backend: "VoiceBackend", film: Film) -> VoiceSpec:
    _require_character(root, cid)
    return transcribe_reference_at(voice_dir(root, cid), cid, backend, film.audio)


def transcribe_reference_at(vdir: Path, name: str, backend: "VoiceBackend",
                            audio: AudioConfig) -> VoiceSpec:
    ref_path = reference_path_at(vdir)
    if not ref_path.exists():
        raise ValueError(f"'{name}' has no reference.wav to transcribe")
    spec = load_voice_at(vdir) or VoiceSpec(source="clone")
    if spec.source == "design":
        if spec.approved is not None:
            raise ValueError(
                f"{name}'s reference.wav is the approved audition {spec.approved} — its ref_text is "
                f"already known (to use your own recording instead, set source: clone in voice.yaml)")
        # A recording the filmmaker dropped in over a drafted, never-approved voice: from now
        # on the character speaks with it.
        spec.source = "clone"
    language = _resolved_language(spec.language, audio)
    spec.ref_text = backend.transcribe(ref_path, language)
    save_voice_at(vdir, spec)
    return spec
