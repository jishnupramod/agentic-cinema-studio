from __future__ import annotations

import math
import os
import struct
import subprocess
import wave
from pathlib import Path

import pytest

from filmkit.audio.backend import FakeVoiceBackend, VoiceError
from filmkit.backends import BackendError
from storykit.models import MusicConfig
from storykit.music import takes as mt
from storykit.music.backend import FakeMusicBackend
from storykit.music.plan import CueSpan, MusicCue, load_picks, set_pick
from storykit.music.prep import duration_of
from storykit.project import StoryError
from storykit.timeline import Timeline

FAST = {"min_gen_s": 4, "margin_s": 10}  # fake beds of a few seconds; the fake backend ends with 8 s of silence

CUE = MusicCue(id="c01", chapter="One", tags="calm piano", bpm=80, key="C major")


@pytest.fixture
def make_story(make_story):
    def make(name="story", script=None, **fields):
        return make_story(name, script, **{**fields, "music": {**FAST, **fields.get("music", {})}})
    return make


def span(length=6.0, id="c01"):
    return CueSpan(id, "One", 0.0, length)


def middle(length=6.0, id="c01"):
    """A cue with neighbours on both sides: the mix plays 1 s of it before and after its span."""
    return CueSpan(id, "Two", 6.0, 6.0 + length, first=False, last=False)


class Words:
    """Voice stub: transcribe returns a chosen string (or raises)."""
    name = "stub"

    def __init__(self, text="", error=None):
        self.text, self.error = text, error

    def check(self, engine):
        pass

    def transcribe(self, wav, language):
        assert language == "en"
        if self.error:
            raise self.error
        return self.text


class HoleBackend(FakeMusicBackend):
    """Tone, a 3.5 s hole, tone."""
    def generate(self, job, template):
        rate = self.RATE
        amp = 32767 * 10 ** (-18 / 20)
        half = int((job.seconds - 3.5) / 2 * rate)
        frames = bytearray()
        for i in range(int(job.seconds * rate)):
            v = int(amp * math.sin(2 * math.pi * 220 * i / rate)) if (i < half or i >= half + int(3.5 * rate)) else 0
            frames += struct.pack("<hh", v, v)
        job.out_dir.mkdir(parents=True, exist_ok=True)
        path = job.out_dir / f"{job.stem}.wav"
        with wave.open(str(path), "wb") as w:
            w.setnchannels(2); w.setsampwidth(2); w.setframerate(rate)
            w.writeframes(bytes(frames))
        return path


def tone_file(path: Path, seconds: float) -> Path:
    subprocess.run(["ffmpeg", "-nostdin", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                    f"sine=frequency=330:duration={seconds}:sample_rate=48000", "-ac", "2", str(path)],
                   check=True, stdin=subprocess.DEVNULL)
    return path


def test_requested_length():
    cfg = MusicConfig()
    assert mt.requested_length(span(5), cfg) == 30
    assert mt.requested_length(span(100), cfg) == 115
    fast = MusicConfig(min_gen_s=5, margin_s=1)
    assert mt.requested_length(span(2), fast) == 5
    assert mt.requested_length(span(10), fast) == 11
    assert mt.requested_length(middle(10), fast) == 13  # what the crossfades play, plus the margin


def test_candidate_end_to_end(make_story):
    p = make_story()
    t = mt.generate_candidate(p, FakeMusicBackend(), Words(), CUE, span(6))
    d = p.root / "music" / "c01"
    assert t.take_id == "m001" and t.outcome == "ok" and t.verdict == "pass" and t.reasons == []
    for name in ("m001.wav", "m001.trim.wav", "m001.bed.wav", "m001.yaml"):
        assert (d / name).is_file(), name
    assert t.file == "m001.wav" and t.bed == "m001.bed.wav"
    assert t.requested_s == 16 and t.prepared_s == pytest.approx(8, abs=0.3)
    assert t.transcript_words == 0 and t.lra is not None
    assert mt.candidates(p, CUE, "ace_step_15_turbo")[0].take_id == "m001"
    assert not list(d.glob(".check-*"))


def test_words_fail(make_story):
    p = make_story()
    t = mt.generate_candidate(p, FakeMusicBackend(), Words("la la la la la"), CUE, span(6))
    assert t.verdict == "fail" and "5 words heard" in t.reasons


def test_voice_error_unchecked(make_story):
    p = make_story()
    t = mt.generate_candidate(p, FakeMusicBackend(), Words(error=VoiceError("down")), CUE, span(6))
    assert t.verdict == "unchecked" and t.reasons == ["could not check: down"]


def test_gap_fail(make_story):
    p = make_story()
    t = mt.generate_candidate(p, HoleBackend(), Words(), CUE, span(14))
    assert t.verdict == "fail" and len(t.gaps) == 1
    assert any(r.startswith("gap ") and r.endswith(" s") for r in t.reasons)


def test_too_short_fail(make_story):
    p = make_story()
    p2 = make_story("s2", music={"margin_s": 0})
    t = mt.generate_candidate(p2, FakeMusicBackend(), Words(), CUE, span(10))
    assert t.verdict == "fail" and t.reasons[-1].startswith("too short (")


def test_too_short_for_the_crossfades_fails(make_story):
    p = make_story(music={"margin_s": 7})
    t = mt.generate_candidate(p, FakeMusicBackend(), Words(), CUE, middle(6))
    # 15 s asked for, the fake's 8 s silent tail trimmed: 7 s covers the span but not 1 s into each neighbour
    assert t.prepared_s == pytest.approx(7, abs=0.3)
    assert t.verdict == "fail" and t.reasons[-1] == "too short (7.0 s < 8.0 s)"


def _bed_take(p, tid, seconds):
    d = p.root / "music" / "c01"
    d.mkdir(parents=True, exist_ok=True)
    tone_file(d / f"{tid}.bed.wav", seconds)
    tpl = p.story.music.template
    t = mt.MusicTake(take_id=tid, cue="c01", tags=CUE.tags, bpm=CUE.bpm, key=CUE.key, template=tpl, seed=1,
                     requested_s=30, inputs_hash=mt.music_hash(CUE, tpl), file=f"{tid}.wav", bed=f"{tid}.bed.wav",
                     prepared_s=seconds, bed_lufs=p.story.music.bed_lufs, verdict="pass", created="now")
    p.write_record(d, t, tid)
    return t


def test_a_bed_as_long_as_the_span_does_not_fit_a_middle_cue(make_story):
    p = make_story()
    tpl = p.story.music.template
    sp = middle(6)  # needs 8 s
    short, exact = _bed_take(p, "m001", 6.0), _bed_take(p, "m002", 8.0)
    assert not mt._fits(short, sp) and mt._fits(exact, sp)
    assert [t.take_id for t in mt.candidates(p, CUE, tpl, sp)] == ["m002"]
    set_pick(p, "c01", "m001")
    assert mt.cue_state(p, CUE, sp, tpl) == "stale" and mt.cue_audio(p, "c01", sp, p.story.music) is None
    assert mt.cue_state(p, CUE, span(6), tpl) == "fresh"  # alone it would have fitted
    set_pick(p, "c01", "m002")
    assert mt.cue_state(p, CUE, sp, tpl) == "fresh"
    assert mt.cue_audio(p, "c01", sp, p.story.music) == p.root / "music" / "c01" / "m002.bed.wav"


def test_backend_error_recorded(make_story):
    p = make_story()
    t = mt.generate_candidate(p, FakeMusicBackend(fail_stems={"m001"}), Words(), CUE, span(6))
    assert t.outcome == "failed" and "m001" in t.error
    assert mt.candidates(p, CUE, "ace_step_15_turbo") == []
    assert (p.root / "music" / "c01" / "m001.yaml").is_file()


def test_two_halves(make_story):
    p = make_story(music={"max_gen_s": 40})
    be = FakeMusicBackend()
    t = mt.generate_candidate(p, be, Words(), CUE, span(40))  # requested 50 > 40
    assert len(be.jobs) == 2 and all(j.seconds == 55 for j in be.jobs)
    assert t.outcome == "ok" and t.file == "m001.wav"
    assert t.verdict == "pass" and t.prepared_s >= 40
    assert not list((p.root / "music" / "c01").glob(".parts-*"))


def test_quiet_point(tmp_path):
    src = tmp_path / "q.wav"
    # 12 s loud, 4 s near-silent, 12 s loud
    fc = ("sine=f=300:d=12:r=48000[a];sine=f=300:d=4:r=48000,volume=-60dB[b];sine=f=300:d=12:r=48000[c];"
          "[a][b][c]concat=n=3:v=0:a=1")
    subprocess.run(["ffmpeg", "-nostdin", "-y", "-loglevel", "error", "-filter_complex", fc, str(src)],
                   check=True, stdin=subprocess.DEVNULL)
    q = mt.quiet_point(src, around=14, window=10)
    assert 12 <= q <= 17


def _take(tid, verdict, lra, **kw):
    return mt.MusicTake(take_id=tid, cue="c01", tags="t", bpm=80, key="C major", template="x", seed=1,
                        requested_s=30, inputs_hash="h", verdict=verdict, lra=lra, created="now", **kw)


def test_rank_order():
    a, b, c, d, e = (_take("m001", "fail", 1.0), _take("m002", "unchecked", 2.0), _take("m003", "pass", 6.0),
                     _take("m004", "pass", 4.2), _take("m005", "pass", None))
    assert mt.rank([]) is None
    best, why = mt.rank([a, b, c, d, e])
    assert best.take_id == "m004" and why == "passed, LRA 4.2 LU"
    assert mt.rank([a, b])[0].take_id == "m002"
    assert mt.rank([_take("m002", "pass", 3.0), _take("m001", "pass", 3.0)])[0].take_id == "m001"
    assert mt.rank([c, e])[0].take_id == "m003"


def test_cue_state(make_story):
    p = make_story()
    tpl = "ace_step_15_turbo"
    sp = span(6)
    assert mt.cue_state(p, CUE, sp, tpl) == "none"
    t = mt.generate_candidate(p, FakeMusicBackend(), Words(), CUE, sp)
    assert mt.cue_state(p, CUE, sp, tpl) == "none"  # no auto-pick
    set_pick(p, "c01", t.take_id)
    assert mt.cue_state(p, CUE, sp, tpl) == "fresh"
    assert mt.cue_state(p, CUE.model_copy(update={"bpm": 90}), sp, tpl) == "stale"
    assert mt.cue_state(p, CUE, span(12), tpl) == "stale"  # grew past what the take covers
    set_pick(p, "c01", "m099")
    assert mt.cue_state(p, CUE, sp, tpl) == "stale"
    bad = mt.generate_candidate(p, FakeMusicBackend(), Words("a b c d e"), CUE, sp)
    set_pick(p, "c01", bad.take_id)
    assert mt.cue_state(p, CUE, sp, tpl) == "needs_you"
    tone_file(p.root / "music" / "c01" / "own.mp3", 5)
    assert mt.cue_state(p, CUE, sp, tpl) == "own"


def test_cue_audio_picked(make_story):
    p = make_story()
    sp = span(6)
    assert mt.cue_audio(p, "c01", sp, p.story.music) is None
    t = mt.generate_candidate(p, FakeMusicBackend(), Words(), CUE, sp)
    set_pick(p, "c01", t.take_id)
    assert mt.cue_audio(p, "c01", sp, p.story.music) == p.root / "music" / "c01" / "m001.bed.wav"


def test_own_file_looped(make_story):
    p = make_story()
    sp = span(30)
    d = p.root / "music" / "c01"
    d.mkdir(parents=True)
    tone_file(d / "own.wav", 12)
    bed = mt.cue_audio(p, "c01", sp, p.story.music)
    assert bed == d / "own.bed.wav"
    assert duration_of(bed) == pytest.approx(30, abs=0.05)
    assert mt.own_info(p, "c01")["looped"] is True
    assert mt.cue_state(p, CUE, sp, "x") == "own"
    m = bed.stat().st_mtime
    assert mt.cue_audio(p, "c01", sp, p.story.music) == bed and bed.stat().st_mtime == m  # cached
    os.utime(d / "own.wav", (m + 10, m + 10))
    mt.cue_audio(p, "c01", sp, p.story.music)
    assert bed.stat().st_mtime > m
    mt.cue_audio(p, "c01", span(60), p.story.music)  # span grew: re-prepared
    assert duration_of(bed) == pytest.approx(60, abs=0.05)


def test_own_file_looped_to_what_a_middle_cue_needs(make_story):
    p = make_story()
    d = p.root / "music" / "c01"
    d.mkdir(parents=True)
    tone_file(d / "own.wav", 11)  # longer than the 10 s span, shorter than the 12 s the crossfades play
    bed = mt.cue_audio(p, "c01", middle(10), p.story.music)
    assert mt.own_info(p, "c01")["looped"] is True
    assert duration_of(bed) == pytest.approx(12, abs=0.05)
    m = bed.stat().st_mtime_ns
    assert mt.cue_audio(p, "c01", middle(10), p.story.music) == bed and bed.stat().st_mtime_ns == m  # cached


def at_level(cfg: MusicConfig, bed_lufs: float) -> MusicConfig:
    return cfg.model_copy(update={"bed_lufs": bed_lufs})


def test_picked_bed_follows_a_changed_bed_lufs(make_story):
    from storykit.render.encode import measure_loudness
    p = make_story()
    sp = span(6)
    t = mt.generate_candidate(p, FakeMusicBackend(), Words(), CUE, sp)
    assert t.bed_lufs == -24.0
    set_pick(p, "c01", t.take_id)
    d = p.root / "music" / "c01"
    record, bed = (d / "m001.yaml").read_text(), (d / "m001.bed.wav").read_bytes()
    louder = at_level(p.story.music, -18.0)
    out = mt.cue_audio(p, "c01", sp, louder)
    assert out == d / "m001.bed-18.0.wav"  # rebuilt from the kept m001.trim.wav, cached by level
    assert measure_loudness(out)["input_i"] == pytest.approx(-18, abs=1.0)
    assert (d / "m001.yaml").read_text() == record and (d / "m001.bed.wav").read_bytes() == bed
    m = out.stat().st_mtime_ns
    assert mt.cue_audio(p, "c01", sp, louder) == out and out.stat().st_mtime_ns == m
    assert mt.cue_audio(p, "c01", sp, p.story.music) == d / "m001.bed.wav"
    assert [x.take_id for x in mt.candidates(p, CUE, p.story.music.template)] == ["m001"]
    assert p.next_id(d, "m") == "m002"


def test_old_take_without_a_recorded_level_counts_as_minus_24(make_story):
    from storykit.render.encode import measure_loudness
    p = make_story()
    t = _bed_take(p, "m001", 8.0)
    d = p.root / "music" / "c01"
    p.write_record(d, t.model_copy(update={"bed_lufs": None}), "m001")
    set_pick(p, "c01", "m001")
    assert mt.cue_audio(p, "c01", span(6), at_level(p.story.music, -24.0)) == d / "m001.bed.wav"
    assert not (d / "m001.trim.wav").exists()  # no trimmed audio: the bed itself is re-levelled
    out = mt.cue_audio(p, "c01", span(6), at_level(p.story.music, -20.0))
    assert out == d / "m001.bed-20.0.wav"
    assert measure_loudness(out)["input_i"] == pytest.approx(-20, abs=1.0)


def test_own_bed_follows_a_changed_bed_lufs(make_story):
    p = make_story()
    d = p.root / "music" / "c01"
    d.mkdir(parents=True)
    tone_file(d / "own.wav", 12)
    bed = mt.cue_audio(p, "c01", span(10), p.story.music)
    assert mt.own_info(p, "c01")["bed_lufs"] == -24.0
    m = bed.stat().st_mtime_ns
    assert mt.cue_audio(p, "c01", span(10), at_level(p.story.music, -18.0)) == bed
    assert bed.stat().st_mtime_ns != m and mt.own_info(p, "c01")["bed_lufs"] == -18.0


def test_own_file_replaced_by_an_older_file_is_noticed(make_story):
    p = make_story()
    d = p.root / "music" / "c01"
    d.mkdir(parents=True)
    src = tone_file(d / "own.wav", 12)
    bed = mt.cue_audio(p, "c01", span(10), p.story.music)
    first = bed.read_bytes()
    # a different track of the same size, downloaded earlier (Finder keeps its old date), dropped in its place
    other = d.parent / "other.wav"
    subprocess.run(["ffmpeg", "-nostdin", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                    "sine=frequency=660:duration=12:sample_rate=48000", "-ac", "2", str(other)],
                   check=True, stdin=subprocess.DEVNULL)
    old = src.stat().st_mtime_ns - 3600 * 10**9
    os.utime(other, ns=(old, old))
    size = src.stat().st_size
    os.replace(other, src)
    assert src.stat().st_size == size and src.stat().st_mtime_ns < bed.stat().st_mtime_ns
    assert mt.cue_audio(p, "c01", span(10), p.story.music) == bed
    assert bed.read_bytes() != first
    info = mt.own_info(p, "c01")
    assert (info["source"], info["size"], info["mtime_ns"]) == ("own.wav", size, old)


def test_own_file_long_not_looped(make_story):
    p = make_story()
    d = p.root / "music" / "c01"
    d.mkdir(parents=True)
    tone_file(d / "own.flac", 20)
    bed = mt.cue_audio(p, "c01", span(10), p.story.music)
    assert mt.own_info(p, "c01")["looped"] is False and mt.own_info(p, "c01")["source"] == "own.flac"
    assert duration_of(bed) == pytest.approx(20, abs=0.1)


def test_own_file_unreadable(make_story):
    p = make_story()
    d = p.root / "music" / "c01"
    d.mkdir(parents=True)
    (d / "own.mp3").write_bytes(b"not audio")
    with pytest.raises(StoryError, match="own.mp3"):
        mt.cue_audio(p, "c01", span(30), p.story.music)


def test_music_problems(make_story):
    p = make_story()

    class Bad(FakeMusicBackend):
        def check(self, template):
            return ["no node"]

    v = FakeVoiceBackend(unavailable=True)
    assert mt.music_problems(p, Bad(), v, p.story.music) == ["no node", "VoiceStudio is not running — open the VoiceStudio app"]
    assert mt.music_problems(p, FakeMusicBackend(), FakeVoiceBackend(), p.story.music) == []


@pytest.fixture
def make_planned(make_story, monkeypatch):
    from storykit.music.plan import MusicPlan, write_plan_if_absent

    def make(candidates):
        p = make_story(music={"candidates": candidates})
        write_plan_if_absent(p, MusicPlan(cues=[CUE]))
        monkeypatch.setattr(mt, "build_timeline", lambda project, allow_missing=False: Timeline(beats=[], total=6.0))
        return p

    return make


@pytest.fixture
def planned(make_planned):
    return make_planned(2)


def test_run_music_budget(planned):
    p = planned
    be = FakeMusicBackend(fail_stems={"m001"})
    out = mt.run_music(p, be, Words())
    assert out[0].made == 1 and "1 failed" in out[0].note and out[0].state == "none"
    assert out[0].candidates == ["m002"]
    out = mt.run_music(p, be, Words())  # failures do not use the budget up: one more ok take
    assert out[0].made == 1 and out[0].candidates == ["m002", "m003"]
    out = mt.run_music(p, be, Words())
    assert out[0].made == 0
    assert load_picks(p) == {}
    out = mt.run_music(p, be, Words(), cue_ids=["c01"], force_new=True)
    assert out[0].made == 2
    with pytest.raises(StoryError):
        mt.run_music(p, be, Words(), cue_ids=["c09"])


def test_run_music_without_a_plan_names_a_real_command(make_story):
    with pytest.raises(StoryError, match=r"^no music.yaml — run acs story music, which drafts it$"):
        mt.run_music(make_story(), FakeMusicBackend(), Words())


def test_run_music_skips_own(planned):
    d = planned.root / "music" / "c01"
    d.mkdir(parents=True)
    tone_file(d / "own.wav", 5)
    be = FakeMusicBackend()
    out = mt.run_music(planned, be, Words())
    assert out[0].state == "own" and out[0].made == 0 and be.jobs == []


def test_approve_music(make_story):
    p = make_story()
    sp = span(6)
    bad = mt.generate_candidate(p, FakeMusicBackend(), Words("a b c d e"), CUE, sp)
    with pytest.raises(ValueError, match="5 words heard"):
        mt.approve_music(p, "c01", bad.take_id)
    mt.approve_music(p, "c01", bad.take_id, force=True)
    assert load_picks(p) == {"c01": "m001"}
    failed = mt.generate_candidate(p, FakeMusicBackend(fail_stems={"m002"}), Words(), CUE, sp)
    with pytest.raises(StoryError):
        mt.approve_music(p, "c01", failed.take_id, force=True)
    with pytest.raises(StoryError):
        mt.approve_music(p, "c01", "m077")


def test_two_halves_silent_half_fails_take(make_story):
    p = make_story(music={"max_gen_s": 40})

    class SilentFirst(FakeMusicBackend):
        def generate(self, job, template):
            path = super().generate(job, template)
            if job.stem == "a":
                with wave.open(str(path), "wb") as w:
                    w.setnchannels(2); w.setsampwidth(2); w.setframerate(self.RATE)
                    w.writeframes(bytes(4 * self.RATE * 10))
            return path

    t = mt.generate_candidate(p, SilentFirst(), Words(), CUE, span(40))
    assert t.outcome == "failed" and "nothing above" in t.error
    t2 = mt.generate_candidate(p, FakeMusicBackend(), Words(), CUE, span(40))
    assert t2.outcome == "ok" and t2.take_id == "m002"


def test_fatal_voice_error_records_then_raises(make_story):
    p = make_story()
    with pytest.raises(VoiceError):
        mt.generate_candidate(p, FakeMusicBackend(), Words(error=VoiceError("down", fatal=True)), CUE, span(6))
    [t] = mt.candidates(p, CUE, "ace_step_15_turbo")
    assert t.verdict == "unchecked" and t.reasons == ["could not check: down"]


def test_rank_numeric_id_tiebreak():
    assert mt.rank([_take("m1000", "pass", 3.0), _take("m999", "pass", 3.0)])[0].take_id == "m999"


def test_outgrown_take_is_replaced(make_planned, monkeypatch):
    p = make_planned(1)
    be = FakeMusicBackend()
    out = mt.run_music(p, be, Words())
    assert out[0].made == 1
    set_pick(p, "c01", "m001")
    old = mt.candidates(p, CUE, "ace_step_15_turbo")[0]
    assert old.prepared_s >= 6 and mt.cue_state(p, CUE, span(6), "ace_step_15_turbo") == "fresh"
    grown = old.prepared_s + 5
    monkeypatch.setattr(mt, "build_timeline", lambda project, allow_missing=False: Timeline(beats=[], total=grown))
    with pytest.raises(ValueError, match="too short"):
        mt.approve_music(p, "c01", "m001")
    mt.approve_music(p, "c01", "m001", force=True)
    assert mt.cue_audio(p, "c01", span(grown), p.story.music) is None
    out = mt.run_music(p, be, Words())
    assert out[0].made == 1 and out[0].candidates == ["m002"]
    assert mt.rank(mt.candidates(p, CUE, "ace_step_15_turbo", span(grown)))[0].take_id == "m002"


def test_approve_hint_adds_force_for_a_failed_take(make_story):
    from storykit.music.cli_view import approve_hints
    p = make_story()
    t = _bed_take(p, "m001", 8.0)
    outcomes = [mt.MusicOutcome("c01", 1, ["m001"], "none")]
    assert approve_hints(p, outcomes, {"c01": span(6)}, {"c01": CUE}) == [
        f"acs story approve music c01 m001 -p {p.root}   # passed"]
    p.write_record(p.root / "music" / "c01", t.model_copy(update={"verdict": "fail", "reasons": ["5 words heard"]}),
                   "m001")
    assert approve_hints(p, outcomes, {"c01": span(6)}, {"c01": CUE}) == [
        f"acs story approve music c01 m001 --force -p {p.root}   # failed: 5 words heard"]
