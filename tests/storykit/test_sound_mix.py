from __future__ import annotations

import struct
import wave

import pytest

from storykit.music.prep import duration_of, find_gaps
from storykit.render.encode import measure_loudness, render_story
from storykit.music import mix as music_mix
from storykit.project import StoryProject
from storykit.sound import mix as sm
from storykit.sound import plan as sp
from storykit.sound import takes as st
from storykit.timeline import build_timeline
from filmkit.audio.sfx import FakeSoundBackend, SoundJob

from .conftest import set_story_fields
from .test_sound_takes import Words


def _sounded(voiced, effects_at=0.5, backend=None, plan=None):
    p = StoryProject.load(voiced)
    images = [b.id for b in p.storyboard().beats if b.kind == "image"]
    plan = plan or sp.SoundPlan(
        ambience=[sp.AmbienceCue(id="a01", first=images[0], last=images[-1], prompt="wind")],
        effects=[sp.EffectCue(id="e01", beat=images[1], at=effects_at, seconds=2, prompt="knock")])
    sp.write_plan_if_absent(p, plan)
    st.run_sound(p, backend or FakeSoundBackend(), Words(""))
    for cue in plan.cues():
        st.approve_sound(p, cue.id, st.rank(st.candidates(p, cue))[0].take_id)
    return p, plan


def test_place_puts_a_clip_at_its_time(tmp_path):
    src = FakeSoundBackend(tail_s=0).generate(SoundJob("x", 1.0, 1, tmp_path / "one.wav"))
    out = tmp_path / "track.wav"
    sm.place([sm.Placed(src, 2.0, 1.0, 0.01, 0.15)], 5.0, out)
    assert duration_of(out) == pytest.approx(5.0, abs=0.02)
    gaps = find_gaps(out, silence_db=-60, min_s=0.5)
    assert gaps[0][0] == pytest.approx(0.0, abs=0.02) and gaps[0][1] == pytest.approx(2.0, abs=0.03)
    assert gaps[1][0] == pytest.approx(3.0, abs=0.05)


def test_effect_lands_on_its_beat_and_ambience_spans_its_window(voiced, tmp_path):
    p, plan = _sounded(voiced)
    tl = build_timeline(p, allow_missing=True)
    effects, missing = sm.effect_clips(p, tl, plan)
    assert missing == [] and effects[0].start == pytest.approx(sp.effect_time(tl, plan.effects[0]))
    amb, missing = sm.ambience_clips(p, tl, plan, tmp_path)
    a, b = sp.ambience_window(tl, plan.ambience[0])
    assert missing == [] and amb[0].start == pytest.approx(a) and amb[0].length == pytest.approx(b - a)
    assert duration_of(amb[0].path) >= amb[0].length - 0.05             # looped when the take was shorter


def test_render_with_sound_keeps_the_master_level(voiced):
    p, _ = _sounded(voiced)
    result = render_story(p, preview=True)
    assert result.sound_missing == [] and result.sound_note is None
    assert measure_loudness(result.video)["input_i"] == pytest.approx(-14, abs=0.6)


def test_missing_and_broken_plans_never_fail_the_render(voiced):
    p = StoryProject.load(voiced)
    r = render_story(p, preview=True)
    assert r.sound_note and "acs story sound" in r.sound_note
    sp.plan_path(p).write_text("effects:\n  - id: e01\n    beat: b999\n    seconds: 2\n    prompt: x\n")
    r = render_story(StoryProject.load(voiced), preview=True)
    assert r.sound_note and "b999" in r.sound_note


def test_a_vanished_beat_leaves_sound_out_with_a_note(voiced):
    p, plan = _sounded(voiced)
    text = sp.plan_path(p).read_text().replace(plan.effects[0].beat, "b999")
    sp.plan_path(p).write_text(text)
    r = render_story(StoryProject.load(voiced), preview=True)
    assert r.sound_note and "b999" in r.sound_note and r.sound_missing == []


class Fixed(FakeSoundBackend):
    """Ignores the requested length, like a model that returns what it likes."""

    def __init__(self, seconds, **kw):
        super().__init__(**kw)
        self.seconds = seconds

    def generate(self, job):
        job = SoundJob(job.prompt, self.seconds, job.seed, job.out)
        return super().generate(job)


def _touching_plan(voiced):
    p = StoryProject.load(voiced)
    beats = p.storyboard().beats
    i = 1                                                           # two neighbouring beats (cards count too)
    return sp.SoundPlan(ambience=[sp.AmbienceCue(id="a01", first=beats[i].id, last=beats[i].id, prompt="wind"),
                                  sp.AmbienceCue(id="a02", first=beats[i + 1].id, last=beats[i + 1].id, prompt="sea")])


def test_a_take_shorter_than_its_window_is_looped_to_cover_it(voiced, tmp_path):
    p, plan = _sounded(voiced, backend=Fixed(5.0, tail_s=0))
    tl = build_timeline(p, allow_missing=True)
    a, b = sp.ambience_window(tl, plan.ambience[0])
    assert b - a > 6.0                                              # longer than the 5 s take plus a crossfade
    amb, missing = sm.ambience_clips(p, tl, plan, tmp_path)
    assert missing == [] and (tmp_path / "a01.loop.wav").is_file()
    assert amb[0].path == tmp_path / "a01.loop.wav"
    assert duration_of(tmp_path / "a01.loop.wav") >= b - a - 0.05


def test_touching_ambience_cues_overlap_and_crossfade(voiced, tmp_path):
    p, plan = _sounded(voiced, plan=_touching_plan(voiced))
    tl = build_timeline(p, allow_missing=True)
    (a1, b1), (a2, b2) = (sp.ambience_window(tl, c) for c in plan.ambience)
    assert b1 == pytest.approx(a2)
    amb, missing = sm.ambience_clips(p, tl, plan, tmp_path)
    first, second = amb
    half = sm.AMBIENCE_FADE_S / 2
    assert first.start == pytest.approx(a1) and first.start + first.length == pytest.approx(b1 + half)
    assert second.start == pytest.approx(a2 - half) and second.start + second.length == pytest.approx(b2)
    assert first.curve == second.curve == "qsin"


def test_a_lone_ambience_cue_does_not_extend_or_qsin(voiced, tmp_path):
    p, plan = _sounded(voiced)
    tl = build_timeline(p, allow_missing=True)
    amb, _ = sm.ambience_clips(p, tl, plan, tmp_path)
    a, b = sp.ambience_window(tl, plan.ambience[0])
    assert amb[0].start == pytest.approx(a) and amb[0].length == pytest.approx(b - a) and amb[0].curve == "tri"


def test_the_effect_sounds_at_its_time_in_the_rendered_track(voiced, tmp_path):
    p, plan = _sounded(voiced, effects_at=0.7)
    tl = build_timeline(p, allow_missing=True)
    missing, note = sm.build_sound_tracks(p, tl, tmp_path / "amb.wav", tmp_path / "eff.wav", tmp_path / "w")
    assert missing == [] and note is None
    first_sound = find_gaps(tmp_path / "eff.wav", silence_db=-50, min_s=0.1)[0][1]
    assert first_sound == pytest.approx(sp.effect_time(tl, plan.effects[0]), abs=0.02)


def test_sound_ducks_by_its_own_depth(voiced, monkeypatch):
    set_story_fields(voiced, sound={"duck_db": 12})
    p, _ = _sounded(voiced)
    seen = []
    real = music_mix.write_envelope

    def spy(path, windows, total_s, duck_db, rate=1000):
        real(path, windows, total_s, duck_db, rate)
        if path.name == "sound_envelope.wav":
            with wave.open(str(path)) as w:
                data = w.readframes(w.getnframes())
            seen.append((duck_db, min(struct.unpack(f"<{len(data) // 2}h", data)) / 32767))

    monkeypatch.setattr(music_mix, "write_envelope", spy)
    render_story(p, preview=True)
    assert len(seen) == 1 and seen[0][0] == 12
    assert seen[0][1] == pytest.approx(10 ** (-12 / 20), rel=0.01)          # music's 6 dB would read 0.5


def test_a_picked_cue_whose_file_vanished_is_missing_while_others_play(voiced, tmp_path):
    p, plan = _sounded(voiced)
    take = st._picked(p, plan.effects[0])
    (st.cue_dir(p, "e01") / take.ready).unlink()
    tl = build_timeline(p, allow_missing=True)
    missing, note = sm.build_sound_tracks(p, tl, tmp_path / "amb.wav", tmp_path / "eff.wav", tmp_path / "w")
    assert missing == ["e01"] and note is None
    assert (tmp_path / "amb.wav").is_file()
    result = render_story(StoryProject.load(voiced), preview=True)
    assert result.sound_missing == ["e01"] and result.video.is_file()


def test_a_clip_running_past_the_end_fades_out_before_the_cut(tmp_path):
    src = FakeSoundBackend(tail_s=0).generate(SoundJob("x", 3.0, 1, tmp_path / "long.wav"))
    out = tmp_path / "track.wav"
    sm.place([sm.Placed(src, 4.0, 3.0, 0.01, 0.15)], 5.0, out)            # would run to 7 s
    with wave.open(str(out)) as w:
        assert w.getnframes() / w.getframerate() == pytest.approx(5.0, abs=0.02)
        data = w.readframes(w.getnframes())
    samples = struct.unpack(f"<{len(data) // 2}h", data)
    tail = max(abs(v) for v in samples[-2 * 48:])                         # the last 1 ms, both channels
    body = max(abs(v) for v in samples[2 * int(4.4 * 48000):2 * int(4.6 * 48000)])
    assert body > 500 and tail < body * 0.05
