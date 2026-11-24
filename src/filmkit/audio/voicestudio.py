"""The only module that knows VoiceStudio's routes, field names and headers."""

from __future__ import annotations

import re
import time
from pathlib import Path

import httpx

from .backend import Synthesis, VoiceError
from .engines import parse_engine

_DEFAULT_RETRY_AFTER_S = 10.0
_MAX_RETRY_AFTER_S = 60.0


def _parse_int(value: str | None) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except ValueError:
        return None


def _parse_float(value: str | None) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except ValueError:
        return None


def _retry_after_seconds(value: str | None) -> float:
    # Retry-After may legally be an HTTP-date, or arrive as garbage; either way a header we
    # can't parse as a non-negative number falls back to the default rather than crashing the
    # run. A huge value is capped so a single wait can't stall a run.
    seconds = _parse_float(value)
    if seconds is None or seconds < 0:
        seconds = _DEFAULT_RETRY_AFTER_S
    return min(seconds, _MAX_RETRY_AFTER_S)


_SENTENCE_BREAK_RE = re.compile(r"[.!?\n]")


def _leading_sentence(description: str) -> str:
    """The fixed attributes -- gender, age, pitch, accent -- live in the drafted
    description's first sentence; the rest is pace/texture/manner notes for the
    filmmaker, in free words VoiceStudio's `/design/describe` parser was never built to
    read (e.g. "softly"/"breathy" misread as the `whisper` style). Only this leading
    sentence is sent to `/design/describe`. A description with no sentence break at all is
    sent whole."""
    match = _SENTENCE_BREAK_RE.search(description)
    if match:
        leading = description[:match.start()].strip()
        if leading:
            return leading
    return description.strip()


def _unexpected(detail: str, fatal: bool = False) -> VoiceError:
    return VoiceError(f"VoiceStudio returned an unexpected reply: {detail}", fatal=fatal)


def _json_object(r: httpx.Response, path: str) -> dict:
    """The JSON object a 200 reply from `path` carries, or a (non-fatal) VoiceError."""
    try:
        body = r.json()
    except ValueError:
        raise _unexpected(f"{path} did not return JSON: {r.text[:100]!r}") from None
    if not isinstance(body, dict):
        raise _unexpected(f"{path} returned {type(body).__name__}, not an object")
    return body


def _string_field(body: dict, key: str, path: str) -> str:
    value = body.get(key)
    if not isinstance(value, str):
        raise _unexpected(f"{path} has no text '{key}'")
    return value


class VoiceStudioBackend:
    name = "voicestudio"

    def __init__(self, url: str, timeout_s: float, transport: httpx.BaseTransport | None = None,
                 sleep=time.sleep, max_busy_retries: int = 6) -> None:
        self.url = url.rstrip("/")
        self.timeout_s = timeout_s
        self.sleep = sleep
        self.max_busy_retries = max_busy_retries
        self._http = httpx.Client(base_url=self.url, timeout=timeout_s, transport=transport)

    def _not_running(self) -> VoiceError:
        return VoiceError(f"VoiceStudio is not running at {self.url} — open the VoiceStudio app", fatal=True)

    def _error_detail(self, r: httpx.Response) -> str:
        try:
            body = r.json()
        except ValueError:
            return r.text[:300]
        detail = body.get("detail") if isinstance(body, dict) else None
        if detail is None:
            return r.text[:300]
        return detail if isinstance(detail, str) else str(detail)

    def _request(self, method: str, path: str, **kw) -> httpx.Response:
        attempts = 0
        while True:
            try:
                r = self._http.request(method, path, **kw)
            except httpx.TimeoutException as e:
                raise VoiceError(f"VoiceStudio timed out at {self.url}{path}") from e
            except httpx.TransportError as e:
                raise self._not_running() from e

            if r.status_code in (503, 429):
                if attempts >= self.max_busy_retries:
                    raise VoiceError(self._error_detail(r))
                self.sleep(_retry_after_seconds(r.headers.get("Retry-After")))
                attempts += 1
                continue

            if r.status_code >= 400:
                raise VoiceError(self._error_detail(r))
            return r

    def check(self, engine: str) -> None:
        engine = parse_engine(engine).vs_id
        try:
            r = self._request("GET", "/engines/tts")
        except VoiceError as e:
            raise VoiceError(e.message, fatal=True) from e

        try:
            body = _json_object(r, "/engines/tts")
        except VoiceError as e:
            raise VoiceError(e.message, fatal=True) from None
        listed = body.get("backends", [])
        if not isinstance(listed, list) or not all(
                isinstance(b, dict) and isinstance(b.get("id"), str) for b in listed):
            raise _unexpected("/engines/tts has a malformed 'backends' list", fatal=True)
        backends = {b["id"]: b for b in listed}
        if engine not in backends:
            ids = ", ".join(sorted(backends)) or "none"
            raise VoiceError(f"VoiceStudio has no engine '{engine}' (available: {ids})", fatal=True)
        b = backends[engine]
        if not b.get("available", False):
            raise VoiceError(
                f"VoiceStudio engine '{engine}' is unavailable: {b.get('reason', 'unknown reason')}",
                fatal=True)

    def describe(self, description: str, engine: str | None = None) -> tuple[str, list[str]]:
        r = self._request("POST", "/design/describe", json={"description": _leading_sentence(description)})
        body = _json_object(r, "/design/describe")
        instruct = _string_field(body, "instruct", "/design/describe")
        unmatched = body.get("unmatched", [])
        if not isinstance(unmatched, list) or not all(isinstance(u, str) for u in unmatched):
            raise _unexpected("/design/describe has a malformed 'unmatched' list")
        return instruct, unmatched

    def synthesize(self, text: str, *, engine: str, seed: int | None = None,
                    language: str | None = None, effect_preset: str = "raw",
                    instruct: str | None = None, ref_audio: Path | None = None,
                    ref_text: str | None = None, duration: float | None = None) -> Synthesis:
        data = {"text": text, "engine": parse_engine(engine).vs_id, "effect_preset": effect_preset}
        if seed is not None:
            data["seed"] = str(seed)
        if language is not None:
            data["language"] = language
        if instruct is not None:
            data["instruct"] = instruct
        if ref_text is not None:
            data["ref_text"] = ref_text
        if duration is not None:
            data["duration"] = str(duration)

        if ref_audio is not None:
            with open(ref_audio, "rb") as f:
                r = self._request("POST", "/generate", data=data,
                                   files={"ref_audio": (Path(ref_audio).name, f)})
        else:
            r = self._request("POST", "/generate", data=data)

        if not r.content.startswith(b"RIFF"):
            raise VoiceError("VoiceStudio returned no audio")

        seed_header = r.headers.get("X-Seed")
        duration_header = r.headers.get("X-Audio-Duration")
        dropped_chunks = r.headers.get("X-OmniVoice-Dropped-Chunks")
        return Synthesis(
            wav=r.content,
            seed=_parse_int(seed_header),
            duration=_parse_float(duration_header),
            dropped=dropped_chunks is not None and dropped_chunks != "0",
            dropped_text=r.headers.get("X-OmniVoice-Dropped-Text", ""),
        )

    def transcribe(self, wav: Path, language: str | None = None) -> str:
        data = {"response_format": "json"}
        if language is not None:
            data["language"] = language
        with open(wav, "rb") as f:
            r = self._request("POST", "/v1/audio/transcriptions", data=data,
                               files={"file": (Path(wav).name, f)})
        return _string_field(_json_object(r, "/v1/audio/transcriptions"), "text", "/v1/audio/transcriptions")
