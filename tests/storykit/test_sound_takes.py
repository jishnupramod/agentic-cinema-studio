from __future__ import annotations

import pytest

from filmkit.audio.backend import VoiceError
from filmkit.audio.sfx import FakeSoundBackend, SoundBackendDown
from filmkit.backends import BackendError
from storykit.project import StoryError, StoryProject
from storykit.render.encode import measure_loudness
from storykit.sound import plan as sp
from storykit.sound import takes as st
from storykit.timeline import build_timeline


class Words:
    name = "stub"

    def __init__(self, text="", error=None):
        self.text, self.error = text, error

    def check(self, engine):
        pass

    def transcribe(self, wav, language):
        if self.error:
            raise self.error
        return self.text


@pytest.fixture
def story(voiced):
    p = StoryProject.load(voiced)
    images = [b.id for b in p.storyboard().beats if b.kind == "image"]
    plan = sp.SoundPlan(ambience=[sp.AmbienceCue(id="a01", first=images[0], last=images[1], prompt="wind")],
                        effects=[sp.EffectCue(id="e01", beat=images[0], seconds=2, prompt="knock")])
    sp.write_plan_if_absent(p, plan)
    return p, plan


def test_requested_lengths(story):
    p, plan = story
    assert st.requested_seconds(plan.effects[0], None) == 2
    assert st.requested_seconds(plan.ambience[0], (10.0, 30.0)) == 25.0
    assert st.requested_seconds(plan.ambience[0], (0.0, 400.0)) == 120


def test_generate_prepares_and_passes(story):
    p, plan = story
    tl = build_timeline(p, allow_missing=True)
    amb = plan.ambience[0]
    take = st.generate_take(p, FakeSoundBackend(), Words(""), amb, sp.ambience_window(tl, amb))
    assert take.outcome == "ok" and take.verdict == "pass" and take.kind == "ambience"
    ready = st.cue_dir(p, "a01") / take.ready
    assert ready.is_file() and take.prepared_s < take.requested_s          # the silent tail was trimmed
    assert measure_loudness(ready)["input_i"] == pytest.approx(-34, abs=1.0)
    eff = st.generate_take(p, FakeSoundBackend(), Words(""), plan.effects[0], None)
    assert measure_loudness(st.cue_dir(p, "e01") / eff.ready)["input_i"] == pytest.approx(-28, abs=1.0)


def test_checks(story):
    p, plan = story
    talk = st.generate_take(p, FakeSoundBackend(), Words("one two three four"), plan.effects[0], None)
    assert talk.verdict == "fail" and "4 words heard" in talk.reasons[0]
    deaf = st.generate_take(p, FakeSoundBackend(), Words(error=VoiceError("down", fatal=False)), plan.effects[0], None)
    assert deaf.verdict == "unchecked"
    failed = st.generate_take(p, FakeSoundBackend(fail_stems={"x003"}), Words(""), plan.effects[0], None)
    assert failed.outcome == "failed" and "fake sound failure" in failed.error


def test_run_pick_state_and_staleness(story):
    p, plan = story
    outs = st.run_sound(p, FakeSoundBackend(), Words(""))
    assert [o.cue for o in outs] == ["a01", "e01"] and all(o.made == 2 for o in outs)
    assert st.cue_state(p, plan.effects[0]) == "none"
    best, why = st.rank(st.candidates(p, plan.effects[0]))
    st.approve_sound(p, "e01", best.take_id)
    assert st.cue_state(p, plan.effects[0]) == "fresh" and st.cue_audio(p, plan.effects[0]).is_file()
    changed = plan.effects[0].model_copy(update={"prompt": "a different knock"})
    assert st.cue_state(p, changed) == "stale" and st.cue_audio(p, changed) is None
    again = st.run_sound(p, FakeSoundBackend(), Words(""))
    assert all(o.made == 0 for o in again)                                  # enough candidates already


def test_approve_refuses_bad_takes(story):
    p, plan = story
    st.generate_take(p, FakeSoundBackend(), Words("lots of words here"), plan.effects[0], None)
    with pytest.raises(StoryError):
        st.approve_sound(p, "e01", "x099")
    with pytest.raises(ValueError):
        st.approve_sound(p, "e01", "x001")
    st.approve_sound(p, "e01", "x001", force=True)
    assert st.cue_state(p, plan.effects[0]) == "needs_you"


def test_level_change_relevels_without_regenerating(story):
    p, plan = story
    take = st.generate_take(p, FakeSoundBackend(), Words(""), plan.effects[0], None)
    st.approve_sound(p, "e01", take.take_id)
    import yaml
    cfg = yaml.safe_load((p.root / "story.yaml").read_text())
    cfg["sound"] = {"effect_lufs": -30}
    (p.root / "story.yaml").write_text(yaml.safe_dump(cfg))
    p2 = StoryProject.load(p.root)
    path = st.cue_audio(p2, plan.effects[0])
    assert path.name == f"{take.take_id}.ready-30.0.wav"
    assert measure_loudness(path)["input_i"] == pytest.approx(-30, abs=1.0)


def test_sound_problems_reports_backend_and_fatal_voice(story):
    p, _ = story

    class Down(FakeSoundBackend):
        def check(self):
            return ["no Stable Audio runtime at /x — run scripts/setup_stable_audio.sh"]

    class Dead(Words):
        def check(self, engine):
            raise VoiceError("VoiceStudio is not running", fatal=True)

    assert st.sound_problems(p, Down(), Words()) == ["no Stable Audio runtime at /x — run scripts/setup_stable_audio.sh"]
    assert st.sound_problems(p, FakeSoundBackend(), Dead()) == ["VoiceStudio is not running"]


def test_run_refuses_without_or_with_a_broken_plan(voiced):
    p = StoryProject.load(voiced)
    with pytest.raises(StoryError, match="no sound.yaml"):
        st.run_sound(p, FakeSoundBackend(), Words(""))
    sp.plan_path(p).write_text("effects:\n  - id: e01\n    beat: b999\n    seconds: 2\n    prompt: x\n")
    with pytest.raises(StoryError, match="unknown beat b999"):
        st.run_sound(p, FakeSoundBackend(), Words(""))


def _padded_lufs(path, tmp_path):
    import subprocess
    padded = tmp_path / "padded.wav"
    subprocess.run(["ffmpeg", "-nostdin", "-y", "-loglevel", "error", "-i", str(path), "-af", "apad=whole_dur=0.5",
                    "-c:a", "pcm_s16le", str(padded)], check=True, stdin=subprocess.DEVNULL)
    return measure_loudness(padded)


def test_a_short_effect_is_levelled_linearly_not_with_the_bed_chain(story, tmp_path):
    p, plan = story
    take = st.generate_take(p, FakeSoundBackend(tail_s=1.75), Words(""), plan.effects[0], None)  # 0.25 s of sound
    assert take.verdict == "pass" and take.prepared_s == pytest.approx(0.25, abs=0.05)
    m = _padded_lufs(st.cue_dir(p, "e01") / take.ready, tmp_path)
    assert m["input_i"] == pytest.approx(-28, abs=1.5) and m["input_tp"] <= -3.0 + 0.2


def test_relevelling_an_effect_uses_the_same_leveller(story, tmp_path):
    import yaml
    p, plan = story
    take = st.generate_take(p, FakeSoundBackend(tail_s=1.75), Words(""), plan.effects[0], None)
    st.approve_sound(p, "e01", take.take_id)
    cfg = yaml.safe_load((p.root / "story.yaml").read_text())
    cfg["sound"] = {"effect_lufs": -22}
    (p.root / "story.yaml").write_text(yaml.safe_dump(cfg))
    path = st.cue_audio(StoryProject.load(p.root), plan.effects[0])
    assert _padded_lufs(path, tmp_path)["input_i"] == pytest.approx(-22, abs=1.5)


def test_prepared_under_the_minimum_fails_too_short(story):
    p, plan = story
    take = st.generate_take(p, FakeSoundBackend(tail_s=1.9), Words(""), plan.effects[0], None)  # 0.1 s of sound
    assert take.verdict == "fail" and any(r.startswith("only 0.") and "s of sound" in r for r in take.reasons)


def test_ambience_gap_inside_the_played_part_fails(story):
    p, plan = story
    amb = plan.ambience[0]

    class Gappy(FakeSoundBackend):
        def generate(self, job):
            out = super().generate(job)
            _hole(out, 6.0, 4.0)
            return out

    take = st.generate_take(p, Gappy(tail_s=0), Words(""), amb, (0.0, 20.0))
    assert take.verdict == "fail" and take.gaps and take.gaps[0][0] == pytest.approx(6.0, abs=0.3)
    assert any(r.startswith("gap ") for r in take.reasons)


def test_ambience_gap_beyond_the_window_is_ignored(story):
    p, plan = story
    amb = plan.ambience[0]

    class Gappy(FakeSoundBackend):
        def generate(self, job):
            out = super().generate(job)
            _hole(out, 9.0, 3.5)
            return out

    take = st.generate_take(p, Gappy(tail_s=0), Words(""), amb, (0.0, 8.0))    # window ends before the hole
    assert take.verdict == "pass" and take.gaps == []


def test_a_gap_that_runs_past_the_window_is_clipped_to_it(story):
    p, plan = story

    class Gappy(FakeSoundBackend):
        def generate(self, job):
            out = super().generate(job)
            _hole(out, 8.0, 4.0)
            return out

    take = st.generate_take(p, Gappy(tail_s=0), Words(""), plan.ambience[0], (0.0, 11.0))
    assert take.verdict == "fail" and take.gaps[0][1] <= 11.0 + 1e-6


def _hole(path, at, length):
    """Silence `length` s of the wav from `at` s (in place)."""
    import wave
    with wave.open(str(path)) as w:
        params, data = w.getparams(), bytearray(w.readframes(w.getnframes()))
    a, b = int(at * params.framerate) * 4, int((at + length) * params.framerate) * 4
    data[a:b] = b"\x00" * (min(b, len(data)) - a)
    with wave.open(str(path), "wb") as w:
        w.setparams(params)
        w.writeframes(bytes(data))


def test_an_ambience_too_short_to_loop_fails_the_take(story):
    p, plan = story
    take = st.generate_take(p, FakeSoundBackend(tail_s=0), Words(""), plan.ambience[0], (0.0, 1.0))
    assert take.outcome == "ok"            # 1 s window + 5 s margin is 6 s: loopable
    short = st.generate_take(p, FakeSoundBackend(tail_s=5.0), Words(""), plan.ambience[0], (0.0, 3.0))
    assert short.outcome == "failed" and "too short to loop" in short.error
    assert short.file is not None


def test_backend_down_records_the_take_then_stops_the_run(story):
    p, plan = story

    class Gated(FakeSoundBackend):
        def generate(self, job):
            self.jobs.append(job)
            raise SoundBackendDown("licence not accepted: open https://example/licence")

    gated = Gated()
    with pytest.raises(SoundBackendDown, match="licence"):
        st.run_sound(p, gated, Words(""))
    assert len(gated.jobs) == 1                                         # no second attempt, no second cue
    recorded = st.takes_of(p, "a01")
    assert len(recorded) == 1 and recorded[0].outcome == "failed" and "licence" in recorded[0].error
    assert not st.cue_dir(p, "e01").exists() or not st.takes_of(p, "e01")


def test_an_ordinary_failure_is_recorded_and_the_run_continues(story):
    p, plan = story

    class Flaky(FakeSoundBackend):
        def generate(self, job):
            if job.out.stem == "x001":
                raise BackendError("exit 2: boom")
            return super().generate(job)

    outs = st.run_sound(p, Flaky(), Words(""))
    assert [o.cue for o in outs] == ["a01", "e01"] and outs[0].made == 1 and "boom" in outs[0].note


def test_unknown_beats_say_how_to_recover(voiced):
    p = StoryProject.load(voiced)
    sp.plan_path(p).write_text("effects:\n  - id: e01\n    beat: b999\n    seconds: 2\n    prompt: x\n")
    with pytest.raises(StoryError, match="delete sound.yaml to have it drafted again"):
        st.run_sound(p, FakeSoundBackend(), Words(""))
