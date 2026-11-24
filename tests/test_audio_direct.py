import dataclasses

import pytest
import yaml

from filmkit import media
from filmkit.audio.backend import FakeVoiceBackend, VoiceError
from filmkit.audio.direct import (
    DialogueOutcome,
    LineStatus,
    attempts_for_line,
    direct_dialogue,
    line_status,
    recommend_line,
)
from filmkit.audio.lines import DialogueLine
from filmkit.audio.takes import DialogueTake, list_dialogue_takes, write_dialogue_take
from filmkit.audio.voices import VoiceSpec, reference_path, save_voice, voice_dir, voice_hash
from filmkit.project import Project

LINE = "It will reach the sea."
SPLIT = "line too long for one clip — split it"


def _setup(make_project, dialogue=None, audio=None, voices=("mira",), clone=()):
    """A project whose shots carry `dialogue` ({shot_id: line}) and whose characters in
    `voices` have an approved design voice (those in `clone` a cloned one)."""
    root = make_project()
    dialogue = {"s01_sh01": f"MIRA: {LINE}"} if dialogue is None else dialogue
    shots = yaml.safe_load((root / "shots.yaml").read_text())
    for s in shots:
        if s["id"] in dialogue:
            s["dialogue"] = dialogue[s["id"]]
    (root / "shots.yaml").write_text(yaml.safe_dump(shots, sort_keys=False))
    if audio:
        film = yaml.safe_load((root / "film.yaml").read_text())
        film["audio"] = audio
        (root / "film.yaml").write_text(yaml.safe_dump(film))
    for cid in voices:
        _voice(root, cid, clone=cid in clone)
    return root


def _voice(root, cid, clone=False, reference=b"reference-audio"):
    if clone:
        save_voice(root, cid, VoiceSpec(source="clone", ref_text="Hello there."))
    else:
        save_voice(root, cid, VoiceSpec(instruct="female, young", seed=7,
                                        ref_text="Hello there.", approved="a001"))
    path = reference_path(root, cid)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(reference)


def _calls(backend, name):
    return [kw for n, kw in backend.calls if n == name]


def _outcome(result, shot_id) -> DialogueOutcome:
    return next(o for o in result.outcomes if o.shot_id == shot_id)


class _Stretchy(FakeVoiceBackend):
    """Ignores the requested duration: speech always comes out at its natural length."""

    def synthesize(self, text, **kw):
        requested = kw.get("duration")
        kw["duration"] = None
        syn = super().synthesize(text, **kw)
        self.calls[-1][1]["duration"] = requested
        return syn


class _InterruptOnTranscribe(FakeVoiceBackend):
    def __init__(self, on_call, **kw):
        super().__init__(**kw)
        self.on_call = on_call
        self.transcribe_calls = 0

    def transcribe(self, wav, language=None):
        self.transcribe_calls += 1
        if self.transcribe_calls == self.on_call:
            raise KeyboardInterrupt
        return super().transcribe(wav, language)


class _FailOnce(FakeVoiceBackend):
    def __init__(self, error, **kw):
        super().__init__(**kw)
        self.error = error

    def synthesize(self, text, **kw):
        if self.error is not None:
            err, self.error = self.error, None
            self.calls.append(("synthesize", dict(kw, text=text)))
            raise err
        return super().synthesize(text, **kw)


# --- the loop -------------------------------------------------------------

def test_pass_first_time(make_project):
    root = _setup(make_project)
    backend = FakeVoiceBackend()
    result = direct_dialogue(Project.load(root), backend, seed=0, log=lambda *_: None)

    assert result.outcomes == [DialogueOutcome("s01_sh01", "mira", "d001", "pass", "")]
    assert result.stopped is None
    assert result.takes_generated == 1 and result.takes_failed == 0
    assert len(_calls(backend, "synthesize")) == 1
    assert len(_calls(backend, "transcribe")) == 1
    assert _calls(backend, "check") == [{"engine": "omnivoice"}]

    [take] = list_dialogue_takes(root, "s01_sh01")
    assert take.outcome == "ok" and take.verdict == "pass" and take.reasons == []
    assert take.speaker == "mira" and take.text == LINE and take.engine == "omnivoice"
    assert take.voice_hash == voice_hash(root, "mira")
    assert take.transcript == LINE and take.wer == 0.0
    assert take.file == "d001.wav" and (root / "takes/s01_sh01/dialogue/d001.wav").exists()
    assert take.duration == pytest.approx(len(LINE) * 0.06, abs=0.01)
    assert take.target_duration is None

    synth = _calls(backend, "synthesize")[0]
    assert synth["ref_audio"] == reference_path(root, "mira")
    assert synth["ref_text"] == "Hello there."
    assert synth["language"] is None and synth["effect_preset"] == "raw"
    assert synth["instruct"] is None and synth["duration"] is None


def test_wer_fail_then_pass(make_project):
    root = _setup(make_project)
    backend = FakeVoiceBackend(transcripts={LINE: ["it will reach the tea party", LINE]})
    result = direct_dialogue(Project.load(root), backend, seed=0, log=lambda *_: None)

    assert _outcome(result, "s01_sh01").recommended == "d002"
    assert _outcome(result, "s01_sh01").flag == "pass"
    first, second = list_dialogue_takes(root, "s01_sh01")
    assert first.verdict == "fail" and first.reasons[0].startswith("wer ")
    assert first.transcript == "it will reach the tea party"
    assert second.verdict == "pass"
    assert _calls(backend, "synthesize")[1]["duration"] is None   # not a length retake
    assert result.takes_generated == 2


LONG_LINE = "It will reach the sea by morning."   # long enough that one wrong word is inside max_wer


def test_extra_leading_word_fails_then_the_clean_take_is_recommended(make_project):
    # acceptance finding: a clone whose ref_text did not match its audio said "Really," before every line
    root = _setup(make_project, dialogue={"s01_sh01": f"MIRA: {LONG_LINE}"})
    backend = FakeVoiceBackend(transcripts={LONG_LINE: ["Really, " + LONG_LINE, LONG_LINE]})
    result = direct_dialogue(Project.load(root), backend, seed=0, log=lambda *_: None)
    assert (_outcome(result, "s01_sh01").recommended, _outcome(result, "s01_sh01").flag) == ("d002", "pass")
    first, second = list_dialogue_takes(root, "s01_sh01")
    assert first.verdict == "fail" and first.reasons == ['extra words at the start: "really"']
    assert first.wer == pytest.approx(1 / 7) and second.verdict == "pass"
    assert _calls(backend, "synthesize")[1]["duration"] is None   # not a length retake


def test_extra_leading_word_on_every_take_needs_you(make_project):
    root = _setup(make_project, dialogue={"s01_sh01": f"MIRA: {LONG_LINE}"})
    backend = FakeVoiceBackend(transcripts={LONG_LINE: ["Really, " + LONG_LINE]})
    result = direct_dialogue(Project.load(root), backend, seed=0, log=lambda *_: None)
    assert _outcome(result, "s01_sh01").flag == "needs_you"


def test_misheard_word_inside_the_threshold_still_passes(make_project):
    root = _setup(make_project, dialogue={"s01_sh01": f"MIRA: {LONG_LINE}"})
    backend = FakeVoiceBackend(transcripts={LONG_LINE: [LONG_LINE.replace("sea", "tea")]})
    result = direct_dialogue(Project.load(root), backend, seed=0, log=lambda *_: None)
    assert (_outcome(result, "s01_sh01").recommended, _outcome(result, "s01_sh01").flag) == ("d001", "pass")


def test_length_fail_retakes_once_at_the_speed_cap_then_asks_for_a_split(make_project):
    root = _setup(make_project, audio={"takes_per_line": 5})
    backend = FakeVoiceBackend(length_per_char=0.2)   # 22 chars -> 4.4 s > 4 - 0.3
    result = direct_dialogue(Project.load(root), backend, seed=0, log=lambda *_: None)

    synths = _calls(backend, "synthesize")
    assert synths[0]["duration"] is None
    assert synths[1]["duration"] == pytest.approx(4.4 / 1.15, abs=0.01)
    assert len(synths) == 2   # d002 at the cap still does not fit: nothing faster is allowed
    first, second = list_dialogue_takes(root, "s01_sh01")
    assert first.verdict == "fail" and first.reasons == ["speech 4.4 s does not fit a 3.7 s slot"]
    assert second.target_duration == pytest.approx(4.4 / 1.15, abs=0.01)
    assert _outcome(result, "s01_sh01").flag == "needs_you"
    assert _outcome(result, "s01_sh01").reason == SPLIT


def test_length_retake_that_fits_passes_on_the_second_take(make_project):
    root = _setup(make_project)
    backend = FakeVoiceBackend(length_per_char=0.18)   # 3.96 s; 3.96 / 1.15 < 3.7
    result = direct_dialogue(Project.load(root), backend, seed=0, log=lambda *_: None)
    assert [c["duration"] for c in _calls(backend, "synthesize")] == [None, pytest.approx(3.7)]
    assert _outcome(result, "s01_sh01").recommended == "d002"
    assert _outcome(result, "s01_sh01").flag == "pass"


@pytest.mark.parametrize("backend_cls", [FakeVoiceBackend, _Stretchy])
def test_requested_durations_never_compress_beyond_the_cap(make_project, backend_cls):
    root = _setup(make_project, audio={"takes_per_line": 6})
    backend = backend_cls(length_per_char=0.2)
    direct_dialogue(Project.load(root), backend, seed=0, log=lambda *_: None)
    natural = list_dialogue_takes(root, "s01_sh01")[0].duration
    requested = [c["duration"] for c in _calls(backend, "synthesize") if c["duration"] is not None]
    assert requested
    assert all(d >= natural / 1.15 - 1e-9 for d in requested)


def test_split_reported_when_the_budget_ends_on_the_capped_take(make_project):
    root = _setup(make_project, audio={"takes_per_line": 2})
    backend = FakeVoiceBackend(length_per_char=0.2)
    result = direct_dialogue(Project.load(root), backend, seed=0, log=lambda *_: None)
    assert len(_calls(backend, "synthesize")) == 2
    assert _outcome(result, "s01_sh01").reason == SPLIT


def test_unmeasurable_take_fails(make_project, monkeypatch):
    def no_probe(path):
        raise media.MediaError("ffprobe failed")

    class _NoDuration(FakeVoiceBackend):
        def synthesize(self, text, **kw):
            return dataclasses.replace(super().synthesize(text, **kw), duration=None)

    monkeypatch.setattr(media, "probe_audio", no_probe)
    root = _setup(make_project, audio={"takes_per_line": 1})
    result = direct_dialogue(Project.load(root), _NoDuration(), seed=0, log=lambda *_: None)
    [take] = list_dialogue_takes(root, "s01_sh01")
    assert take.duration is None and take.verdict == "fail"
    assert take.reasons == ["could not measure the take's length"]
    assert _outcome(result, "s01_sh01").flag == "needs_you"


def test_shots_yaml_untouched_by_a_run(make_project):
    root = _setup(make_project, dialogue={"s01_sh01": f"MIRA: {LINE}", "s01_sh02": "BOB: Hi."})
    before = (root / "shots.yaml").read_bytes()
    direct_dialogue(Project.load(root), FakeVoiceBackend(transcripts={LINE: "wrong"}), seed=0,
                    log=lambda *_: None)
    assert (root / "shots.yaml").read_bytes() == before


def test_no_backend_call_when_every_line_already_passes(make_project):
    root = _setup(make_project, dialogue={"s01_sh01": f"MIRA: {LINE}", "s01_sh02": "MIRA: Look!"})
    direct_dialogue(Project.load(root), FakeVoiceBackend(), seed=0, log=lambda *_: None)
    backend = FakeVoiceBackend(unavailable=True)
    result = direct_dialogue(Project.load(root), backend, log=lambda *_: None)
    assert [o.flag for o in result.outcomes] == ["pass", "pass"]
    assert backend.calls == []


def test_budget_used_up_recommends_the_lowest_wer(make_project):
    root = _setup(make_project)
    backend = FakeVoiceBackend(transcripts={LINE: [
        "nothing like it at all", "it will reach the tea", "completely different words here"]})
    result = direct_dialogue(Project.load(root), backend, seed=0, log=lambda *_: None)

    assert result.outcomes == [DialogueOutcome("s01_sh01", "mira", "d002", "needs_you",
                                               "take budget used up")]
    assert len(list_dialogue_takes(root, "s01_sh01")) == 3
    assert len(_calls(backend, "synthesize")) == 3


def test_budget_follows_takes_per_line(make_project):
    root = _setup(make_project, audio={"takes_per_line": 1})
    backend = FakeVoiceBackend(transcripts={LINE: "wrong"})
    result = direct_dialogue(Project.load(root), backend, seed=0, log=lambda *_: None)
    assert _outcome(result, "s01_sh01").flag == "needs_you"
    assert len(_calls(backend, "synthesize")) == 1


def test_too_long_at_the_speed_cap_asks_for_a_split(make_project):
    root = _setup(make_project, audio={"takes_per_line": 5})
    backend = _Stretchy(length_per_char=0.2)   # always ~4.4 s, whatever is requested
    result = direct_dialogue(Project.load(root), backend, seed=0, log=lambda *_: None)

    outcome = _outcome(result, "s01_sh01")
    assert outcome.flag == "needs_you" and outcome.reason == SPLIT
    assert outcome.recommended in {"d001", "d002"}
    assert len(_calls(backend, "synthesize")) == 2   # stopped before the budget


def test_split_is_reported_again_on_a_rerun(make_project):
    root = _setup(make_project, audio={"takes_per_line": 5})
    direct_dialogue(Project.load(root), _Stretchy(length_per_char=0.2), seed=0, log=lambda *_: None)
    backend = _Stretchy(length_per_char=0.2)
    result = direct_dialogue(Project.load(root), backend, seed=0, log=lambda *_: None)
    assert _outcome(result, "s01_sh01").reason == SPLIT
    assert _calls(backend, "synthesize") == []


def test_resume_after_interrupt_checks_the_unchecked_take(make_project):
    root = _setup(make_project)
    backend = _InterruptOnTranscribe(2, transcripts={LINE: ["it will reach the tea party", LINE]})
    with pytest.raises(KeyboardInterrupt):
        direct_dialogue(Project.load(root), backend, seed=0, log=lambda *_: None)

    takes = list_dialogue_takes(root, "s01_sh01")
    assert [t.take_id for t in takes] == ["d001", "d002"]
    assert takes[1].outcome == "ok" and takes[1].verdict is None

    fresh = FakeVoiceBackend()
    result = direct_dialogue(Project.load(root), fresh, seed=0, log=lambda *_: None)
    assert _calls(fresh, "synthesize") == []
    assert len(_calls(fresh, "transcribe")) == 1
    assert _outcome(result, "s01_sh01").recommended == "d002"
    assert _outcome(result, "s01_sh01").flag == "pass"
    takes = list_dialogue_takes(root, "s01_sh01")
    assert [t.take_id for t in takes] == ["d001", "d002"]
    assert takes[1].verdict == "pass"


def test_unchecked_take_counts_toward_the_budget(make_project):
    root = _setup(make_project, audio={"takes_per_line": 2})
    backend = _InterruptOnTranscribe(2, transcripts={LINE: "wrong"})
    with pytest.raises(KeyboardInterrupt):
        direct_dialogue(Project.load(root), backend, seed=0, log=lambda *_: None)
    fresh = FakeVoiceBackend(transcripts={LINE: "wrong"})
    result = direct_dialogue(Project.load(root), fresh, seed=0, log=lambda *_: None)
    assert _calls(fresh, "synthesize") == []
    assert _outcome(result, "s01_sh01").reason == "take budget used up"


def test_changed_text_starts_a_fresh_set(make_project):
    root = _setup(make_project, audio={"takes_per_line": 1})
    direct_dialogue(Project.load(root), FakeVoiceBackend(transcripts={LINE: "wrong"}),
                    seed=0, log=lambda *_: None)
    project = Project.load(root)
    project.update_shot("s01_sh01", lambda s: setattr(s, "dialogue", "MIRA: The boat is gone."))

    backend = FakeVoiceBackend()
    result = direct_dialogue(Project.load(root), backend, seed=0, log=lambda *_: None)
    assert len(_calls(backend, "synthesize")) == 1
    assert _outcome(result, "s01_sh01").recommended == "d002"
    assert _outcome(result, "s01_sh01").flag == "pass"


def test_replaced_reference_starts_a_fresh_set(make_project):
    root = _setup(make_project)
    direct_dialogue(Project.load(root), FakeVoiceBackend(), seed=0, log=lambda *_: None)
    reference_path(root, "mira").write_bytes(b"a different voice")

    backend = FakeVoiceBackend()
    result = direct_dialogue(Project.load(root), backend, seed=0, log=lambda *_: None)
    assert len(_calls(backend, "synthesize")) == 1
    assert _outcome(result, "s01_sh01").recommended == "d002"
    assert list_dialogue_takes(root, "s01_sh01")[1].voice_hash == voice_hash(root, "mira")


def test_existing_pass_generates_nothing(make_project):
    root = _setup(make_project)
    direct_dialogue(Project.load(root), FakeVoiceBackend(), seed=0, log=lambda *_: None)
    backend = FakeVoiceBackend()
    result = direct_dialogue(Project.load(root), backend, seed=0, log=lambda *_: None)
    assert _outcome(result, "s01_sh01").flag == "pass"
    assert _calls(backend, "synthesize") == [] and _calls(backend, "transcribe") == []


# --- targets, skips ----------------------------------------------------------

def test_skipped_reasons(make_project):
    root = _setup(make_project, dialogue={
        "s01_sh01": "BOB: Who am I?",
        "s01_sh02": "TOM: Hello.",
        "s02_sh01": "no speaker here",
    })
    backend = FakeVoiceBackend()
    result = direct_dialogue(Project.load(root), backend, seed=0, log=lambda *_: None)

    assert [o.flag for o in result.outcomes] == ["skipped"] * 3
    assert "not a character" in _outcome(result, "s01_sh01").reason
    assert _outcome(result, "s01_sh01").speaker is None
    tom = _outcome(result, "s01_sh02")
    assert tom.speaker == "tom" and "no voice" in tom.reason
    assert "no speaker" in _outcome(result, "s02_sh01").reason
    assert _calls(backend, "synthesize") == []


def test_clone_without_ref_text_is_skipped(make_project):
    root = _setup(make_project, voices=())
    save_voice(root, "mira", VoiceSpec(source="clone"))
    reference_path(root, "mira").write_bytes(b"recording")
    result = direct_dialogue(Project.load(root), FakeVoiceBackend(), log=lambda *_: None)
    assert _outcome(result, "s01_sh01").flag == "skipped"
    assert "ref_text" in _outcome(result, "s01_sh01").reason


def test_missing_reference_is_skipped(make_project):
    root = _setup(make_project)
    reference_path(root, "mira").unlink()
    result = direct_dialogue(Project.load(root), FakeVoiceBackend(), log=lambda *_: None)
    assert _outcome(result, "s01_sh01").flag == "skipped"
    assert "reference.wav" in _outcome(result, "s01_sh01").reason


def test_malformed_voice_yaml_is_skipped_with_the_parse_error(make_project):
    root = _setup(make_project)
    (voice_dir(root, "mira") / "voice.yaml").write_text("source: not-a-real-source\n")
    result = direct_dialogue(Project.load(root), FakeVoiceBackend(), log=lambda *_: None)
    outcome = _outcome(result, "s01_sh01")
    assert outcome.flag == "skipped"
    assert outcome.speaker == "mira"
    assert "voice.yaml" in outcome.reason


def test_line_status_reports_a_malformed_voice_yaml_as_a_reason_not_a_raise(make_project):
    root = _setup(make_project)
    (voice_dir(root, "mira") / "voice.yaml").write_text("source: not-a-real-source\n")
    project = Project.load(root)

    status = line_status(project, project.shot("s01_sh01"))

    assert isinstance(status, LineStatus)
    assert status.speaker == "mira"
    assert status.spec is None and status.vhash is None
    assert status.reason is not None and "voice.yaml" in status.reason


def test_line_status_ready_carries_the_spec_and_voice_hash(make_project):
    root = _setup(make_project)
    project = Project.load(root)

    status = line_status(project, project.shot("s01_sh01"))

    assert status.reason is None
    assert status.speaker == "mira"
    assert status.line.text == LINE
    assert status.spec is not None and status.spec.approved == "a001"
    assert status.vhash == voice_hash(root, "mira")


def test_named_shot_without_dialogue_is_skipped(make_project):
    root = _setup(make_project)
    result = direct_dialogue(Project.load(root), FakeVoiceBackend(), shot_ids=["s01_sh02"],
                             log=lambda *_: None)
    assert result.outcomes == [DialogueOutcome("s01_sh02", None, None, "skipped", "no dialogue")]


def test_default_targets_skip_approved_and_lineless_shots(make_project):
    root = _setup(make_project, dialogue={"s01_sh01": f"MIRA: {LINE}", "s01_sh02": "MIRA: Look!"})
    direct_dialogue(Project.load(root), FakeVoiceBackend(), seed=0, log=lambda *_: None)
    project = Project.load(root)
    project.update_shot("s01_sh01", lambda s: setattr(s.approved, "dialogue", "d001"))

    backend = FakeVoiceBackend()
    result = direct_dialogue(Project.load(root), backend, log=lambda *_: None)
    assert [o.shot_id for o in result.outcomes] == ["s01_sh02"]


def test_named_approved_shot_is_reported_not_regenerated(make_project):
    root = _setup(make_project)
    direct_dialogue(Project.load(root), FakeVoiceBackend(), seed=0, log=lambda *_: None)
    Project.load(root).update_shot("s01_sh01", lambda s: setattr(s.approved, "dialogue", "d001"))

    backend = FakeVoiceBackend()
    result = direct_dialogue(Project.load(root), backend, shot_ids=["s01_sh01"], log=lambda *_: None)
    assert result.outcomes == [DialogueOutcome("s01_sh01", "mira", "d001", "approved", "")]
    assert _calls(backend, "synthesize") == []


def test_named_approved_shot_with_a_new_voice_is_redone(make_project):
    root = _setup(make_project)
    direct_dialogue(Project.load(root), FakeVoiceBackend(), seed=0, log=lambda *_: None)
    Project.load(root).update_shot("s01_sh01", lambda s: setattr(s.approved, "dialogue", "d001"))
    reference_path(root, "mira").write_bytes(b"a different voice")

    backend = FakeVoiceBackend()
    result = direct_dialogue(Project.load(root), backend, shot_ids=["s01_sh01"], log=lambda *_: None)
    assert _outcome(result, "s01_sh01").flag == "pass"
    assert _outcome(result, "s01_sh01").recommended == "d002"


# --- errors -----------------------------------------------------------------

def test_preflight_failure_raises_before_any_work(make_project):
    root = _setup(make_project)
    backend = FakeVoiceBackend(unavailable=True)
    with pytest.raises(VoiceError) as exc:
        direct_dialogue(Project.load(root), backend, log=lambda *_: None)
    assert exc.value.fatal
    assert _calls(backend, "synthesize") == []


def test_preflight_once_per_distinct_engine(make_project):
    root = _setup(make_project, dialogue={"s01_sh01": f"MIRA: {LINE}", "s01_sh02": "TOM: Look!",
                                          "s02_sh01": "TOM: Wait."},
                  voices=("mira", "tom"))
    save_voice(root, "tom", VoiceSpec(instruct="male", ref_text="Hi.", approved="a001", engine="qwen"))
    backend = FakeVoiceBackend()
    direct_dialogue(Project.load(root), backend, seed=0, log=lambda *_: None)
    assert sorted(c["engine"] for c in _calls(backend, "check")) == ["omnivoice", "qwen"]   # the test film has no engine line: omnivoice
    assert backend.calls[0][0] == "check" and backend.calls[1][0] == "check"
    assert [c["engine"] for c in _calls(backend, "synthesize")] == ["omnivoice", "qwen", "qwen"]


def test_preflight_refuses_a_language_qwen3_does_not_speak(make_project):
    root = _setup(make_project, audio={"engine": "qwen3", "language": "hi"})
    backend = FakeVoiceBackend()
    with pytest.raises(VoiceError) as exc:
        direct_dialogue(Project.load(root), backend, log=lambda *_: None)
    assert exc.value.fatal and "doesn't speak 'hi'" in exc.value.message
    assert _calls(backend, "synthesize") == []


def test_preflight_language_follows_the_voices_engine(make_project):
    root = _setup(make_project, audio={"engine": "voicestudio:omnivoice", "language": "hi"})
    backend = FakeVoiceBackend()
    direct_dialogue(Project.load(root), backend, seed=0, log=lambda *_: None)   # VoiceStudio speaks Hindi
    save_voice(root, "mira", VoiceSpec(instruct="female, young", seed=7, ref_text="Hello there.",
                                       approved="a001", engine="qwen3"))
    backend = FakeVoiceBackend()                                                   # mira moved to qwen3
    with pytest.raises(VoiceError, match="doesn't speak 'hi'"):
        direct_dialogue(Project.load(root), backend, shot_ids=["s01_sh01"], log=lambda *_: None)
    assert _calls(backend, "synthesize") == []


def test_fatal_error_stops_the_run(make_project):
    root = _setup(make_project, dialogue={"s01_sh01": f"MIRA: {LINE}", "s01_sh02": "MIRA: Look!"})
    backend = FakeVoiceBackend(errors={LINE: VoiceError("VoiceStudio went away", fatal=True)})
    result = direct_dialogue(Project.load(root), backend, seed=0, log=lambda *_: None)

    assert result.stopped == "VoiceStudio went away"
    assert [o.shot_id for o in result.outcomes] == ["s01_sh01"]
    assert _outcome(result, "s01_sh01").flag == "needs_you"
    assert list_dialogue_takes(root, "s01_sh01") == []   # no budget spent
    assert all(c["text"] == LINE for c in _calls(backend, "synthesize"))


def test_nonfatal_error_is_a_failed_take_that_counts(make_project):
    root = _setup(make_project)
    backend = _FailOnce(VoiceError("timed out"))
    result = direct_dialogue(Project.load(root), backend, seed=0, log=lambda *_: None)

    first, second = list_dialogue_takes(root, "s01_sh01")
    assert first.outcome == "failed" and first.error == "timed out" and first.file is None
    assert first.voice_hash == voice_hash(root, "mira") and first.text == LINE
    assert second.outcome == "ok" and second.verdict == "pass"
    assert _outcome(result, "s01_sh01").recommended == "d002"
    assert result.takes_generated == 2 and result.takes_failed == 1


def test_every_take_failing_needs_you_with_no_pick(make_project):
    root = _setup(make_project)
    backend = FakeVoiceBackend(errors={LINE: VoiceError("bad request")})
    result = direct_dialogue(Project.load(root), backend, seed=0, log=lambda *_: None)
    outcome = _outcome(result, "s01_sh01")
    assert outcome.flag == "needs_you" and outcome.recommended is None
    assert "bad request" in outcome.reason
    assert result.takes_failed == 3


class _TranscribeError(FakeVoiceBackend):
    def transcribe(self, wav, language=None):
        self.calls.append(("transcribe", {"wav": wav, "language": language}))
        raise VoiceError("transcription timed out")


class _Dropping(FakeVoiceBackend):
    def synthesize(self, text, **kw):
        syn = super().synthesize(text, **kw)
        return dataclasses.replace(syn, dropped=True, dropped_text="sea")


def test_nonfatal_transcription_error_leaves_the_take_unchecked(make_project):
    root = _setup(make_project, dialogue={"s01_sh01": f"MIRA: {LINE}", "s01_sh02": "MIRA: Look!"})
    result = direct_dialogue(Project.load(root), _TranscribeError(), seed=0, log=lambda *_: None)
    assert result.stopped is None
    assert [o.shot_id for o in result.outcomes] == ["s01_sh01", "s01_sh02"]
    assert "transcription timed out" in _outcome(result, "s01_sh01").reason
    [take] = list_dialogue_takes(root, "s01_sh01")
    assert take.outcome == "ok" and take.verdict is None

    backend = FakeVoiceBackend()
    result = direct_dialogue(Project.load(root), backend, seed=0, log=lambda *_: None)
    assert _calls(backend, "synthesize") == []
    assert _outcome(result, "s01_sh01").flag == "pass"


def test_dropped_text_fails_even_when_checked_on_a_rerun(make_project):
    root = _setup(make_project, audio={"takes_per_line": 1})
    backend = _InterruptOnTranscribe(1)
    backend.synthesize = _Dropping().synthesize
    with pytest.raises(KeyboardInterrupt):
        direct_dialogue(Project.load(root), backend, seed=0, log=lambda *_: None)
    result = direct_dialogue(Project.load(root), FakeVoiceBackend(), seed=0, log=lambda *_: None)
    [take] = list_dialogue_takes(root, "s01_sh01")
    assert take.verdict == "fail" and take.reasons == ["text dropped by the engine"]
    assert _outcome(result, "s01_sh01").flag == "needs_you"


def test_recommend_line_tolerates_a_missing_wer():
    attempts = [_take("d001", verdict="fail", wer=None), _take("d002", verdict="fail", wer=0.3)]
    assert recommend_line(attempts)[0] == "d002"


# --- seeds, language, delivery ------------------------------------------------

def test_seeds_are_seed_plus_ordinal(make_project):
    root = _setup(make_project)
    backend = FakeVoiceBackend(transcripts={LINE: ["wrong", "wrong", LINE]})
    direct_dialogue(Project.load(root), backend, seed=100, log=lambda *_: None)
    assert [c["seed"] for c in _calls(backend, "synthesize")] == [100, 101, 102]
    assert [t.seed for t in list_dialogue_takes(root, "s01_sh01")] == [100, 101, 102]


def test_random_seeds_without_seed(make_project):
    root = _setup(make_project)
    backend = FakeVoiceBackend()
    direct_dialogue(Project.load(root), backend, log=lambda *_: None)
    seed = _calls(backend, "synthesize")[0]["seed"]
    assert isinstance(seed, int) and 0 <= seed < 2**32


def test_language_hint_goes_to_synthesis_and_transcription(make_project):
    root = _setup(make_project, audio={"language": "en"})
    backend = FakeVoiceBackend()
    direct_dialogue(Project.load(root), backend, seed=0, log=lambda *_: None)
    assert _calls(backend, "synthesize")[0]["language"] == "en"
    assert _calls(backend, "transcribe")[0]["language"] == "en"


def test_delivery_hint_appended_for_design_voices(make_project):
    root = _setup(make_project, dialogue={"s01_sh01": f"MIRA: (whispering) {LINE}"}, audio={"engine": "voicestudio:omnivoice"})
    backend = FakeVoiceBackend()
    direct_dialogue(Project.load(root), backend, seed=0, log=lambda *_: None)
    assert _calls(backend, "synthesize")[0]["instruct"] == "female, young, whispering"
    assert _calls(backend, "synthesize")[0]["text"] == LINE
    assert list_dialogue_takes(root, "s01_sh01")[0].delivery == "whispering"


def test_clone_voices_get_no_instruct(make_project):
    root = _setup(make_project, dialogue={"s01_sh01": f"MIRA: (whispering) {LINE}"}, clone=("mira",))
    backend = FakeVoiceBackend()
    result = direct_dialogue(Project.load(root), backend, seed=0, log=lambda *_: None)
    assert _outcome(result, "s01_sh01").flag == "pass"
    assert _calls(backend, "synthesize")[0]["instruct"] is None


class _Vocabulary(FakeVoiceBackend):
    """Like VoiceStudio: `instruct` is a closed vocabulary, and a delivery hint must be mapped
    through `describe` first."""

    WORDS = {"female", "young", "whisper"}
    MAP = {"whispering": ("whisper", []), "softly": ("", ["softly"])}

    def describe(self, description, engine=None):
        self.calls.append(("describe", {"description": description, "engine": engine}))
        return self.MAP[description]

    def synthesize(self, text, **kw):
        instruct = kw.get("instruct")
        bad = [w for w in (instruct or "").split(", ") if w and w not in self.WORDS]
        if bad:
            self.calls.append(("synthesize", dict(kw, text=text)))
            raise VoiceError(f"Unsupported instruct items found in {instruct}: {bad}")
        return super().synthesize(text, **kw)


def test_delivery_hint_is_mapped_to_the_engine_vocabulary(make_project):
    root = _setup(make_project, dialogue={"s01_sh01": f"MIRA: (whispering) {LINE}",
                                          "s01_sh02": "MIRA: (softly) Look!"}, audio={"engine": "voicestudio:omnivoice"})
    backend = _Vocabulary()
    result = direct_dialogue(Project.load(root), backend, seed=0, log=lambda *_: None)

    assert _outcome(result, "s01_sh01").flag == "pass"
    assert _outcome(result, "s01_sh02").flag == "pass"
    assert result.takes_failed == 0
    whisper, soft = _calls(backend, "synthesize")
    assert whisper["instruct"] == "female, young, whisper"
    assert soft["instruct"] is None

    [take] = list_dialogue_takes(root, "s01_sh01")
    assert take.delivery == "whispering"
    assert take.delivery_applied == "whisper" and take.delivery_ignored == []
    [take] = list_dialogue_takes(root, "s01_sh02")
    assert take.delivery == "softly"
    assert take.delivery_applied is None and take.delivery_ignored == ["softly"]


def test_describe_is_called_once_per_distinct_hint(make_project):
    root = _setup(make_project, dialogue={"s01_sh01": f"MIRA: (whispering) {LINE}",
                                          "s01_sh02": "MIRA: (whispering) Look!",
                                          "s02_sh01": "TOM: (softly) Go on."},
                  voices=("mira", "tom"), audio={"engine": "voicestudio:omnivoice"})
    backend = _Vocabulary(transcripts={LINE: ["wrong", "wrong", LINE]})
    direct_dialogue(Project.load(root), backend, seed=0, log=lambda *_: None)
    assert len(_calls(backend, "synthesize")) == 5
    assert [c["description"] for c in _calls(backend, "describe")] == ["whispering", "softly"]


def test_delivery_tokens_already_in_the_voice_are_not_repeated(make_project):
    root = _setup(make_project, dialogue={"s01_sh01": f"MIRA: (whispering) {LINE}"}, audio={"engine": "voicestudio:omnivoice"})

    class _Young(_Vocabulary):
        MAP = {"whispering": ("young, whisper", [])}

    backend = _Young()
    direct_dialogue(Project.load(root), backend, seed=0, log=lambda *_: None)
    assert _calls(backend, "synthesize")[0]["instruct"] == "female, young, whisper"
    assert list_dialogue_takes(root, "s01_sh01")[0].delivery_applied == "young, whisper"


def test_nonfatal_describe_error_records_the_hint_as_ignored(make_project):
    root = _setup(make_project, dialogue={"s01_sh01": f"MIRA: (whispering) {LINE}"}, audio={"engine": "voicestudio:omnivoice"})

    class _DescribeFails(_Vocabulary):
        def describe(self, description, engine=None):
            self.calls.append(("describe", {"description": description, "engine": engine}))
            raise VoiceError("describe timed out")

    backend = _DescribeFails()
    result = direct_dialogue(Project.load(root), backend, seed=0, log=lambda *_: None)
    assert _calls(backend, "describe")                       # the mapping was really attempted
    assert _outcome(result, "s01_sh01").flag == "pass" and result.stopped is None
    assert _calls(backend, "synthesize")[0]["instruct"] is None
    [take] = list_dialogue_takes(root, "s01_sh01")
    assert take.delivery_applied is None and take.delivery_ignored == ["whispering"]


def test_fatal_describe_error_stops_the_run(make_project):
    root = _setup(make_project, dialogue={"s01_sh01": f"MIRA: (whispering) {LINE}",
                                          "s01_sh02": "MIRA: Look!"}, audio={"engine": "voicestudio:omnivoice"})

    class _DescribeGone(_Vocabulary):
        def describe(self, description, engine=None):
            raise VoiceError("VoiceStudio went away", fatal=True)

    backend = _DescribeGone()
    result = direct_dialogue(Project.load(root), backend, seed=0, log=lambda *_: None)
    assert result.stopped == "VoiceStudio went away"
    assert [o.shot_id for o in result.outcomes] == ["s01_sh01"]
    assert _calls(backend, "synthesize") == []
    assert list_dialogue_takes(root, "s01_sh01") == []


def test_clone_voices_never_describe_a_hint(make_project):
    root = _setup(make_project, dialogue={"s01_sh01": f"MIRA: (whispering) {LINE}"}, clone=("mira",),
                  audio={"engine": "voicestudio:omnivoice"})
    backend = _Vocabulary()
    result = direct_dialogue(Project.load(root), backend, seed=0, log=lambda *_: None)
    assert _outcome(result, "s01_sh01").flag == "pass"
    assert _calls(backend, "describe") == []
    assert _calls(backend, "synthesize")[0]["instruct"] is None
    take = list_dialogue_takes(root, "s01_sh01")[0]
    assert take.delivery_applied is None and take.delivery_ignored == []


# --- attempts_for_line / recommend_line -----------------------------------------

def _take(tid, **kw):
    fields = dict(take_id=tid, shot_id="s01_sh01", outcome="ok", speaker="mira", text=LINE,
                  engine="omnivoice", voice_hash="h1", file=f"{tid}.wav")
    fields.update(kw)
    return DialogueTake(**fields)


def test_attempts_for_line_filters_by_voice_and_text(make_project):
    root = make_project()
    write_dialogue_take(root, _take("d001"))
    write_dialogue_take(root, _take("d002", voice_hash="h2"))
    write_dialogue_take(root, _take("d003", text="Other words."))
    write_dialogue_take(root, _take("d004", outcome="failed", file=None, error="x"))
    line = DialogueLine("MIRA", "mira", LINE, None)
    assert [a.take_id for a in attempts_for_line(root, "s01_sh01", line, "h1", "omnivoice")] == ["d001", "d004"]
    # the same engine under either spelling; another engine starts a fresh set
    assert [a.take_id for a in attempts_for_line(root, "s01_sh01", line, "h1", "voicestudio:omnivoice")] == ["d001", "d004"]
    assert attempts_for_line(root, "s01_sh01", line, "h1", "qwen3") == []


def test_recommend_line_latest_pass_wins():
    attempts = [_take("d001", verdict="pass", wer=0.0), _take("d002", verdict="fail", wer=0.5),
                _take("d003", verdict="pass", wer=0.1)]
    assert recommend_line(attempts) == ("d003", "pass", "")


def test_recommend_line_lowest_wer_latest_on_ties():
    attempts = [_take("d001", verdict="fail", wer=0.2), _take("d002", verdict="fail", wer=0.4),
                _take("d003", verdict="fail", wer=0.2), _take("d004", outcome="failed", file=None)]
    assert recommend_line(attempts) == ("d003", "needs_you", "take budget used up")


def test_recommend_line_ignores_unchecked_and_failed():
    attempts = [_take("d001", outcome="failed", file=None, error="boom"), _take("d002")]
    take_id, flag, reason = recommend_line(attempts)
    assert take_id is None and flag == "needs_you" and reason


def test_recommend_line_empty():
    take_id, flag, _ = recommend_line([])
    assert take_id is None and flag == "needs_you"


# --- freshness ----------------------------------------------------------------

def test_stale_dialogue_is_targeted_and_recommended(make_project):
    from filmkit.audio.approve import recommended_dialogue
    root = _setup(make_project)
    direct_dialogue(Project.load(root), FakeVoiceBackend(), seed=0, log=lambda *_: None)
    Project.load(root).update_shot("s01_sh01", lambda s: setattr(s.approved, "dialogue", "d001"))
    p = Project.load(root)
    assert recommended_dialogue(p, p.shot("s01_sh01")) is None             # approved and fresh
    assert direct_dialogue(p, FakeVoiceBackend(), log=lambda *_: None).outcomes == []

    shots = yaml.safe_load((root / "shots.yaml").read_text())
    shots[0]["dialogue"] = "MIRA: The sea is far."
    (root / "shots.yaml").write_text(yaml.safe_dump(shots, sort_keys=False))
    p = Project.load(root)
    result = direct_dialogue(p, FakeVoiceBackend(), seed=0, log=lambda *_: None)
    assert [(o.shot_id, o.recommended, o.flag) for o in result.outcomes] == [("s01_sh01", "d002", "pass")]
    assert recommended_dialogue(p, p.shot("s01_sh01")) == "d002"


def test_qwen3_projects_do_not_map_delivery_hints(make_project):
    root = _setup(make_project, dialogue={"s01_sh01": f"MIRA: (whispering) {LINE}",
                                          "s01_sh02": "MIRA: (whispering) Look!"},
                  audio={"engine": "qwen3"})
    backend = _Vocabulary()
    logs = []
    result = direct_dialogue(Project.load(root), backend, seed=0, log=logs.append)
    assert _outcome(result, "s01_sh01").flag == "pass"
    assert _calls(backend, "describe") == []
    assert all(c["instruct"] is None for c in _calls(backend, "synthesize"))
    for sid in ("s01_sh01", "s01_sh02"):
        [take] = list_dialogue_takes(root, sid)
        assert take.delivery_applied is None and take.delivery_ignored == ["whispering"]
    assert sum("need a VoiceStudio engine" in str(m) for m in logs) == 1
