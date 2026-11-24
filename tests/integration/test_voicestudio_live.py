"""Live check of the real voice path: VoiceStudioBackend -> the running VoiceStudio app
(OmniVoice engine) -> audition, approve, and the full direct_dialogue loop. Every other
audio test uses FakeVoiceBackend; this is the one place that proves the real path works
end to end.

Opt-in only (pytest.mark.voicestudio, deselected by default via addopts). Skipped outright
if the VoiceStudio app is not reachable. Never touches films/.
"""

from __future__ import annotations

import time
from pathlib import Path

import httpx
import pytest
import yaml

from filmkit.audio.direct import direct_dialogue
from filmkit.audio.takes import list_dialogue_takes
from filmkit.audio.voicestudio import VoiceStudioBackend
from filmkit.audio.voices import VoiceSpec, approve_audition, audition, save_voice, voice_ready
from filmkit.project import Project
from filmkit.scaffold import init_project

pytestmark = pytest.mark.voicestudio

VOICESTUDIO_URL = "http://127.0.0.1:3900"
LINE_ONE = "The sea is very far, kanna."
LINE_TWO = "(whispering) Go on."


class _TimedBackend:
    """Wraps a real VoiceBackend and records wall-clock timing for every call, so this test
    can report per-call timings in bench/NOTES.md without touching production code."""

    name = "voicestudio-timed"

    def __init__(self, inner) -> None:
        self.inner = inner
        self.timings: list[tuple[str, float]] = []

    def _timed(self, name, fn, *args, **kwargs):
        started = time.monotonic()
        result = fn(*args, **kwargs)
        self.timings.append((name, time.monotonic() - started))
        return result

    def check(self, engine):
        return self._timed("check", self.inner.check, engine)

    def describe(self, description):
        return self._timed("describe", self.inner.describe, description)

    def synthesize(self, *args, **kwargs):
        return self._timed("synthesize", self.inner.synthesize, *args, **kwargs)

    def transcribe(self, wav, language=None):
        return self._timed("transcribe", self.inner.transcribe, wav, language)


def _live_available() -> bool:
    try:
        r = httpx.get(f"{VOICESTUDIO_URL}/engines/tts", timeout=5.0)
        return r.status_code < 500
    except httpx.TransportError:
        return False


def _build_project(root: Path) -> Project:
    init_project(root, title="Live Dialogue Check", blank=True)

    (root / "bible/characters/appa/refs").mkdir(parents=True, exist_ok=True)
    (root / "bible/characters/appa/character.yaml").write_text(
        yaml.safe_dump({
            "name": "Appa",
            "description": "elderly man, low pitch, indian accent",
            "tokens": "Appa, an elderly Indian fisherman with a low, weathered voice",
        }, sort_keys=False)
    )
    # The voice's own VoiceSpec.description (fed to VoiceStudio's /design/describe by
    # `audition()`) is separate from the bible Character.description above; both get the
    # same text here since the brief gives one description for the character.
    save_voice(root, "appa", VoiceSpec(description="elderly man, low pitch, indian accent"))

    (root / "bible/locations/shore/refs").mkdir(parents=True, exist_ok=True)
    (root / "bible/locations/shore/location.yaml").write_text(
        yaml.safe_dump({"name": "Shore", "tokens": "a quiet shoreline at dusk"}, sort_keys=False)
    )

    shots = [
        {"id": "s01_sh01", "scene": "s01", "duration": 3, "characters": ["appa"],
         "location": "shore", "action": "Appa looks out at the water",
         "dialogue": f"APPA: {LINE_ONE}"},
        {"id": "s01_sh02", "scene": "s01", "duration": 3, "characters": ["appa"],
         "location": "shore", "action": "Appa turns and gestures toward the boat",
         "dialogue": f"APPA: {LINE_TWO}"},
    ]
    (root / "shots.yaml").write_text(yaml.safe_dump(shots, sort_keys=False, allow_unicode=True))

    return Project.load(root)


def test_dialogue_live_check(tmp_path):
    if not _live_available():
        pytest.skip(f"VoiceStudio app not reachable at {VOICESTUDIO_URL}")

    project = _build_project(tmp_path / "film")
    real_backend = VoiceStudioBackend(VOICESTUDIO_URL, timeout_s=project.film.audio.timeout_s)
    backend = _TimedBackend(real_backend)

    # --- audition: 2 candidates, both playable WAVs -----------------------
    started = time.monotonic()
    records, unmatched = audition(
        project.root, "appa", backend, project.film, count=2, line=LINE_ONE
    )
    audition_elapsed = time.monotonic() - started

    assert len(records) == 2
    auditions_dir = project.root / "bible/characters/appa/voice/auditions"
    for rec in records:
        wav_path = auditions_dir / rec.file
        assert wav_path.exists()
        data = wav_path.read_bytes()
        assert data.startswith(b"RIFF"), f"{rec.audition_id} is not a playable WAV"
        assert len(data) > 44  # more than just a WAV header

    print(f"\naudition: {audition_elapsed:.2f}s for {len(records)} candidates, unmatched={unmatched!r}")
    for rec in records:
        print(f"  {rec.audition_id}: seed={rec.seed} duration={rec.duration} instruct={rec.instruct!r}")

    # --- approve the first candidate ---------------------------------------
    approve_audition(project.root, "appa", records[0].audition_id)
    assert voice_ready(project.root, "appa") is None

    # --- direct_dialogue: both shots pass ----------------------------------
    started = time.monotonic()
    result = direct_dialogue(project, backend, log=print)
    direct_elapsed = time.monotonic() - started

    print(f"\ndirect_dialogue: {direct_elapsed:.2f}s, "
          f"takes_generated={result.takes_generated} takes_failed={result.takes_failed} "
          f"stopped={result.stopped!r}")

    print("\ntimings by call:")
    for name, seconds in backend.timings:
        print(f"  {name}: {seconds:.2f}s")

    assert result.stopped is None, f"direct_dialogue stopped early: {result.stopped}"
    assert len(result.outcomes) == 2

    for outcome in result.outcomes:
        takes = list_dialogue_takes(project.root, outcome.shot_id)
        take = next((t for t in takes if t.take_id == outcome.recommended), None)
        print(f"\n{outcome.shot_id}: flag={outcome.flag} recommended={outcome.recommended} "
              f"reason={outcome.reason!r}")
        for a in takes:
            print(f"  attempt {a.take_id}: outcome={a.outcome} error={a.error!r} "
                  f"transcript={a.transcript!r} wer={a.wer} verdict={a.verdict} "
                  f"reasons={a.reasons!r} elapsed_s={a.elapsed_s}")
        if take is not None:
            print(f"  --> recommended sidecar={take!r}")

        assert outcome.flag == "pass", (
            f"{outcome.shot_id}: expected flag 'pass', got {outcome.flag!r} "
            f"reason={outcome.reason!r} take={take!r}"
        )
        assert take is not None, f"{outcome.shot_id}: recommended take '{outcome.recommended}' not found"
        assert take.wer is not None and take.wer <= 0.15, (
            f"{outcome.shot_id}: wer {take.wer} exceeds 0.15 — {take!r}"
        )
