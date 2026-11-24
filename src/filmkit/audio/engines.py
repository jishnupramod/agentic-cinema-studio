"""Voice engine strings and their licences.

An engine is `qwen3` (the local Qwen3-TTS runtime, the default) or `voicestudio:<id>` (an engine of the optional
VoiceStudio app). A bare id other than `qwen3` -- `omnivoice` in every project made before the runtime existed --
means `voicestudio:<id>`, so old projects keep working unchanged."""
from __future__ import annotations

from filmkit.env import env_flag

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Callable, Literal

if TYPE_CHECKING:
    from ..models import AudioConfig
    from .backend import Synthesis, VoiceBackend

QWEN3 = "qwen3"
DEFAULT_RUNTIME = "~/qwen3-voice"
_VS = "voicestudio:"
_NONCOMMERCIAL = {"omnivoice", "omnivoice-gguf"}


@dataclass(frozen=True)
class Engine:
    kind: Literal["qwen3", "voicestudio"]
    vs_id: str | None


@dataclass(frozen=True)
class Licence:
    kind: Literal["commercial", "noncommercial", "unknown"]
    text: str


def parse_engine(s: str) -> Engine:
    v = (s or "").strip()
    if v.lower() == QWEN3:
        return Engine("qwen3", None)
    vs_id = v[len(_VS):].strip() if v.lower().startswith(_VS) else v
    if not vs_id:
        raise ValueError(f"no voice engine named in '{s}' — use 'qwen3' or 'voicestudio:<engine>'")
    return Engine("voicestudio", vs_id)


# Projects made before the Qwen3 runtime have no engine line; omnivoice was the only engine then, so a
# file that doesn't name one keeps meaning it ("re-voice only on request"). Loaders apply this to the
# raw mapping; it is deliberately not a model default, so new projects still start on qwen3.
LEGACY_ENGINE = "omnivoice"


def with_legacy_engine(mapping):
    """`mapping` (an audio:/voice: block, or None for a missing one) with LEGACY_ENGINE filled in when it
    names no engine. Returns a new dict. Anything else (a hand-edited `voice: qwen3`) comes back unchanged,
    so the model's validation reports it the usual way."""
    if mapping is not None and not isinstance(mapping, dict):
        return mapping
    out = dict(mapping or {})
    if not out.get("engine"):
        out["engine"] = LEGACY_ENGINE
    return out


def canonical_engine(s: str) -> str:
    e = parse_engine(s)
    return QWEN3 if e.kind == "qwen3" else _VS + e.vs_id


def engine_licence(s: str) -> Licence:
    e = parse_engine(s)
    if e.kind == "qwen3":
        return Licence("commercial", "Qwen3-TTS, Apache-2.0 — fine for monetised videos")
    if e.vs_id.lower() in _NONCOMMERCIAL:
        return Licence("noncommercial", "OmniVoice weights are CC-BY-NC — not for monetised videos; "
                                        "re-voice with qwen3 first")
    return Licence("unknown", f"VoiceStudio engine '{e.vs_id}' — check its licence before monetising")


class RoutingVoiceBackend:
    """One VoiceBackend that sends each call to Qwen3 or VoiceStudio by engine string. Each real backend is built
    on first use, so a Qwen3-only project never needs VoiceStudio (or its URL) and vice versa. Transcription has
    no engine argument; it follows the project's engine."""

    name = "routing"

    def __init__(self, audio: "AudioConfig", *, make_qwen3: Callable[[], "VoiceBackend"] | None = None,
                 make_voicestudio: Callable[[], "VoiceBackend"] | None = None) -> None:
        self._audio = audio
        self._make = {"qwen3": make_qwen3 or self._default_qwen3,
                      "voicestudio": make_voicestudio or self._default_voicestudio}
        self._built: dict[str, "VoiceBackend"] = {}

    def _default_qwen3(self) -> "VoiceBackend":
        from .qwen3 import Qwen3Backend       # qwen3 imports this module, so not at the top
        return Qwen3Backend(self._audio.runtime, self._audio.timeout_s)

    def _default_voicestudio(self) -> "VoiceBackend":
        from .voicestudio import VoiceStudioBackend
        return VoiceStudioBackend(self._audio.url, self._audio.timeout_s)

    def _for(self, engine: str | None) -> "VoiceBackend":
        kind = parse_engine(engine if engine is not None else self._audio.engine).kind
        if kind not in self._built:
            self._built[kind] = self._make[kind]()
        return self._built[kind]

    def check(self, engine: str) -> None:
        self._for(engine).check(engine)

    def describe(self, description: str, engine: str | None = None) -> tuple[str, list[str]]:
        return self._for(engine).describe(description, engine)

    def synthesize(self, text: str, *, engine: str, **kw) -> "Synthesis":
        return self._for(engine).synthesize(text, engine=engine, **kw)

    def transcribe(self, wav: Path, language: str | None = None) -> str:
        return self._for(None).transcribe(wav, language)

    def close(self) -> None:
        for backend in self._built.values():
            close = getattr(backend, "close", None)
            if close is not None:
                close()


def make_voice_backend(audio: "AudioConfig") -> "VoiceBackend":
    """`ACS_FAKE_VOICE=1` -> `FakeVoiceBackend()`; else a router over the real backends."""
    if env_flag("FAKE_VOICE"):
        from .backend import FakeVoiceBackend
        return FakeVoiceBackend()
    return RoutingVoiceBackend(audio)
