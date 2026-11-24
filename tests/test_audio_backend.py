import wave

import pytest
from filmkit import media
from filmkit.audio.backend import FakeVoiceBackend, Synthesis, VoiceError


def test_voice_error_exposes_message_and_fatal():
    e = VoiceError("boom", fatal=True)
    assert e.message == "boom" and e.fatal is True


def test_voice_error_defaults_to_not_fatal():
    assert VoiceError("boom").fatal is False


def test_fake_check_ok_records_call():
    backend = FakeVoiceBackend()
    backend.check("omnivoice")
    assert backend.calls == [("check", {"engine": "omnivoice"})]


def test_fake_check_unavailable_raises_fatal():
    backend = FakeVoiceBackend(unavailable=True)
    with pytest.raises(VoiceError) as exc:
        backend.check("omnivoice")
    assert exc.value.fatal is True


def test_fake_describe_lowercases_and_has_no_unmatched():
    instruct, unmatched = FakeVoiceBackend().describe("Male, Elderly")
    assert instruct == "male, elderly"
    assert unmatched == []


def test_fake_synthesize_produces_readable_wav(tmp_path):
    backend = FakeVoiceBackend()
    synth = backend.synthesize("Hello there.", engine="omnivoice", seed=None,
                                language=None, effect_preset="raw")
    assert isinstance(synth, Synthesis)
    wav_path = tmp_path / "take.wav"
    wav_path.write_bytes(synth.wav)
    with wave.open(str(wav_path), "rb") as w:
        assert w.getnchannels() == 1
        assert w.getsampwidth() == 2
        assert w.getframerate() == 24000
    duration = media.probe_audio(wav_path)
    assert duration == pytest.approx(synth.duration, abs=0.05)


def test_fake_synthesize_length_default_from_text():
    backend = FakeVoiceBackend(length_per_char=0.06)
    synth = backend.synthesize("hi", engine="omnivoice", seed=None, language=None, effect_preset="raw")
    # max(0.5, 2 * 0.06) == 0.5
    assert synth.duration == pytest.approx(0.5)
    assert synth.seed == 1


def test_fake_synthesize_length_honours_explicit_duration():
    backend = FakeVoiceBackend()
    synth = backend.synthesize("a long line of dialogue text", engine="omnivoice",
                                seed=None, language=None, effect_preset="raw", duration=3.0)
    assert synth.duration == 3.0


def test_fake_synthesize_scales_default_length_by_seed():
    backend = FakeVoiceBackend(length_per_char=0.06)
    text = "a longer line of text here"
    base = max(0.5, len(text) * 0.06)
    synth = backend.synthesize(text, engine="omnivoice", seed=3, language=None, effect_preset="raw")
    assert synth.duration == pytest.approx(base * (1 + (3 % 7) / 100))
    assert synth.seed == 3


def test_fake_synthesize_explicit_duration_ignores_seed_scaling():
    backend = FakeVoiceBackend()
    synth = backend.synthesize("hello", engine="omnivoice", seed=3, language=None,
                                effect_preset="raw", duration=2.0)
    assert synth.duration == 2.0


def test_fake_synthesize_seed_counter_increments_when_no_seed_given():
    backend = FakeVoiceBackend()
    s1 = backend.synthesize("one", engine="omnivoice", seed=None, language=None, effect_preset="raw")
    s2 = backend.synthesize("two", engine="omnivoice", seed=None, language=None, effect_preset="raw")
    assert (s1.seed, s2.seed) == (1, 2)


def test_fake_synthesize_different_texts_same_length_differ_in_bytes():
    backend = FakeVoiceBackend()
    a = backend.synthesize("aaaaa", engine="omnivoice", seed=None, language=None, effect_preset="raw", duration=1.0)
    b = backend.synthesize("bbbbb", engine="omnivoice", seed=None, language=None, effect_preset="raw", duration=1.0)
    assert a.wav != b.wav


def test_fake_synthesize_raises_injected_error():
    err = VoiceError("nope", fatal=False)
    backend = FakeVoiceBackend(errors={"bad line": err})
    with pytest.raises(VoiceError, match="nope"):
        backend.synthesize("bad line", engine="omnivoice", seed=None, language=None, effect_preset="raw")


def test_fake_transcribe_round_trips_through_registry(tmp_path):
    backend = FakeVoiceBackend()
    synth = backend.synthesize("Round trip line.", engine="omnivoice", seed=None,
                                language=None, effect_preset="raw")
    wav_path = tmp_path / "take.wav"
    wav_path.write_bytes(synth.wav)
    assert backend.transcribe(wav_path, language=None) == "Round trip line."


def test_fake_transcribe_works_from_a_fresh_instance_in_same_process(tmp_path):
    first = FakeVoiceBackend()
    synth = first.synthesize("Shared registry line.", engine="omnivoice", seed=None,
                              language=None, effect_preset="raw")
    wav_path = tmp_path / "take.wav"
    wav_path.write_bytes(synth.wav)
    second = FakeVoiceBackend()
    assert second.transcribe(wav_path, language=None) == "Shared registry line."


def test_fake_transcribe_unknown_audio_returns_empty_string(tmp_path):
    wav_path = tmp_path / "unknown.wav"
    with wave.open(str(wav_path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(24000)
        w.writeframes(b"\x00\x00" * 100)
    assert FakeVoiceBackend().transcribe(wav_path, language=None) == ""


def test_fake_transcribe_override_string_always_returned(tmp_path):
    backend = FakeVoiceBackend(transcripts={"Line one.": "override text"})
    synth = backend.synthesize("Line one.", engine="omnivoice", seed=None, language=None, effect_preset="raw")
    wav_path = tmp_path / "take.wav"
    wav_path.write_bytes(synth.wav)
    assert backend.transcribe(wav_path, language=None) == "override text"
    assert backend.transcribe(wav_path, language=None) == "override text"


def test_fake_transcribe_override_list_consumed_then_repeats_last(tmp_path):
    backend = FakeVoiceBackend(transcripts={"Line two.": ["first", "second"]})
    synth = backend.synthesize("Line two.", engine="omnivoice", seed=None, language=None, effect_preset="raw")
    wav_path = tmp_path / "take.wav"
    wav_path.write_bytes(synth.wav)
    assert backend.transcribe(wav_path, language=None) == "first"
    assert backend.transcribe(wav_path, language=None) == "second"
    assert backend.transcribe(wav_path, language=None) == "second"


def test_fake_records_synthesize_and_transcribe_calls(tmp_path):
    backend = FakeVoiceBackend()
    synth = backend.synthesize("Recorded.", engine="omnivoice", seed=7, language="en",
                                effect_preset="broadcast")
    wav_path = tmp_path / "take.wav"
    wav_path.write_bytes(synth.wav)
    backend.transcribe(wav_path, language="en")
    kinds = [c[0] for c in backend.calls]
    assert kinds == ["synthesize", "transcribe"]
    assert backend.calls[0][1]["text"] == "Recorded."
    assert backend.calls[0][1]["seed"] == 7
    assert backend.calls[1][1]["language"] == "en"
