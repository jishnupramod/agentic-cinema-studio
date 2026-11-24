import hashlib
import json

import pytest

from filmkit.audio import sound_takes as core
from filmkit.audio.backend import FakeVoiceBackend
from filmkit.audio.sfx import FakeSoundBackend, SoundBackendDown
from filmkit.backends import BackendError
from filmkit.models import SoundConfig


def test_hash_matches_the_storykit_formula():
    old = lambda d: hashlib.sha256(json.dumps(d, sort_keys=True).encode()).hexdigest()[:12]
    assert core.sound_hash("effect", " a roar ", "small-sfx", 6.0) == old(
        {"kind": "effect", "prompt": "a roar", "model": "small-sfx", "seconds": 6.0})
    assert core.sound_hash("ambience", "wind", "small-sfx", None) == old(
        {"kind": "ambience", "prompt": "wind", "model": "small-sfx"})


def test_requested_seconds():
    assert core.requested_seconds("effect", 4.0, None) == 4.0
    assert core.requested_seconds("ambience", None, 20.0) == 25.0
    assert core.requested_seconds("ambience", None, 300.0) == 120.0
    assert core.requested_seconds("ambience", None, None) == 35.0


def _make(tmp_path, backend=None, kind="effect", **kw):
    args = dict(cue_id="e01", kind=kind, prompt="a door knock", seconds=2.0 if kind == "effect" else None,
                span_s=None if kind == "effect" else 10.0, model="small-sfx",
                lufs=-28.0 if kind == "effect" else -34.0, cfg=SoundConfig())
    args.update(kw)
    return core.make_take(tmp_path / "e01", backend or FakeSoundBackend(), FakeVoiceBackend(), **args)


def test_make_take_prepares_checks_and_records(tmp_path):
    t = _make(tmp_path)
    assert t.take_id == "x001" and t.outcome == "ok" and t.verdict == "pass" and t.level_lufs == -28.0
    assert (tmp_path / "e01" / "x001.ready.wav").is_file() and (tmp_path / "e01" / "x001.yaml").is_file()
    again = core.read_takes(tmp_path / "e01")
    assert [x.take_id for x in again] == ["x001"] and again[0] == t
    assert core.next_take_id(tmp_path / "e01") == "x002"


def test_states_rank_and_relevel(tmp_path):
    t = _make(tmp_path)
    h = core.sound_hash("effect", "a door knock", "small-sfx", 2.0)
    takes = core.read_takes(tmp_path / "e01")
    assert core.candidates(takes, h) == takes and core.rank(takes) == (t, "passed")
    assert core.pick_state(takes, None, h) == "none"
    assert core.pick_state(takes, "x001", h) == "fresh"
    assert core.pick_state(takes, "x001", "other") == "stale"
    assert core.pick_state(takes, "x009", h) == "stale"
    p = core.ready_audio(tmp_path / "e01", t, "effect", -30.0)
    assert p.name == "x001.ready-30.0.wav" and p.is_file()
    assert core.ready_audio(tmp_path / "e01", t, "effect", -28.0).name == "x001.ready.wav"


def test_backend_down_is_recorded_then_raised(tmp_path):
    class Down(FakeSoundBackend):
        def generate(self, job):
            raise SoundBackendDown("licence")
    with pytest.raises(SoundBackendDown):
        _make(tmp_path, Down())
    (rec,) = core.read_takes(tmp_path / "e01")
    assert rec.outcome == "failed" and rec.error == "licence"


def test_ordinary_failure_is_recorded_and_returned(tmp_path):
    class Flaky(FakeSoundBackend):
        def generate(self, job):
            raise BackendError("boom")
    t = _make(tmp_path, Flaky())
    assert t.outcome == "failed" and t.error == "boom"
