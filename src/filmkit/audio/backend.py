"""Voice backend protocol, VoiceError, Synthesis, and the in-process fake backend used by
every test that isn't marked `voicestudio`."""

from __future__ import annotations

import hashlib
import wave
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from struct import pack_into
from typing import Protocol

_SAMPLE_RATE = 24000

# sha256(wav bytes) -> text it was synthesized from. Module-level so a fresh FakeVoiceBackend
# can still transcribe takes a previous instance produced earlier in the same process.
_REGISTRY: dict[str, str] = {}


class VoiceError(Exception):
    def __init__(self, message: str, fatal: bool = False) -> None:
        super().__init__(message)
        self.message = message
        self.fatal = fatal


@dataclass(frozen=True)
class Synthesis:
    wav: bytes
    seed: int | None
    duration: float | None
    dropped: bool
    dropped_text: str


class VoiceBackend(Protocol):
    name: str

    def check(self, engine: str) -> None:
        """Pre-flight; raises VoiceError(fatal=True) when the engine isn't usable."""
        ...

    def describe(self, description: str, engine: str | None = None) -> tuple[str, list[str]]:
        ...

    def synthesize(self, text: str, *, engine: str, seed: int | None, language: str | None,
                    effect_preset: str, instruct: str | None = None, ref_audio: Path | None = None,
                    ref_text: str | None = None, duration: float | None = None) -> Synthesis:
        ...

    def transcribe(self, wav: Path, language: str | None) -> str:
        ...


def _make_wav(text: str, duration_s: float) -> bytes:
    """A mono 24 kHz 16-bit PCM WAV of silence, `duration_s` seconds long, with a handful of
    leading samples derived from `text`'s hash so two different texts of the same length never
    produce identical bytes."""
    n_frames = max(1, round(duration_s * _SAMPLE_RATE))
    digest = hashlib.sha256(text.encode()).digest()
    frames = bytearray(n_frames * 2)
    for i in range(min(8, n_frames)):
        value = (digest[i] << 8 | digest[(i + 1) % len(digest)]) - 32768
        pack_into("<h", frames, i * 2, value)
    buf = BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(_SAMPLE_RATE)
        w.writeframes(bytes(frames))
    return buf.getvalue()


class FakeVoiceBackend:
    name = "fake"

    def __init__(self, transcripts: dict[str, str | list[str]] | None = None,
                 length_per_char: float = 0.06, errors: dict[str, VoiceError] | None = None,
                 unavailable: bool = False) -> None:
        self.transcripts: dict[str, list[str]] = {
            text: (list(value) if isinstance(value, list) else [value])
            for text, value in (transcripts or {}).items()
        }
        self.length_per_char = length_per_char
        self.errors = errors or {}
        self.unavailable = unavailable
        self.calls: list[tuple[str, dict]] = []
        self._seed_counter = 0

    def check(self, engine: str) -> None:
        self.calls.append(("check", {"engine": engine}))
        if self.unavailable:
            raise VoiceError("VoiceStudio is not running — open the VoiceStudio app", fatal=True)

    def describe(self, description: str, engine: str | None = None) -> tuple[str, list[str]]:
        self.calls.append(("describe", {"description": description, "engine": engine}))
        return description.lower(), []

    def synthesize(self, text: str, *, engine: str, seed: int | None = None,
                    language: str | None = None, effect_preset: str = "raw",
                    instruct: str | None = None, ref_audio: Path | None = None,
                    ref_text: str | None = None, duration: float | None = None) -> Synthesis:
        self.calls.append(("synthesize", {
            "text": text, "engine": engine, "seed": seed, "language": language,
            "effect_preset": effect_preset, "instruct": instruct, "ref_audio": ref_audio,
            "ref_text": ref_text, "duration": duration,
        }))
        if text in self.errors:
            raise self.errors[text]

        if seed is None:
            self._seed_counter += 1
            used_seed = self._seed_counter
        else:
            used_seed = seed

        if duration is not None:
            length_s = duration
        else:
            length_s = max(0.5, len(text) * self.length_per_char)
            if seed is not None:
                length_s = length_s * (1 + (seed % 7) / 100)

        wav = _make_wav(text, length_s)
        _REGISTRY[hashlib.sha256(wav).hexdigest()] = text
        return Synthesis(wav=wav, seed=used_seed, duration=length_s, dropped=False, dropped_text="")

    def transcribe(self, wav: Path, language: str | None = None) -> str:
        self.calls.append(("transcribe", {"wav": wav, "language": language}))
        data = Path(wav).read_bytes()
        text = _REGISTRY.get(hashlib.sha256(data).hexdigest())
        if text is None:
            return ""
        overrides = self.transcripts.get(text)
        if overrides:
            return overrides.pop(0) if len(overrides) > 1 else overrides[0]
        return text
