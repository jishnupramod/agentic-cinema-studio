import json
import wave
from io import BytesIO

import httpx
import pytest
from filmkit.audio.backend import VoiceError
from filmkit.audio.voicestudio import VoiceStudioBackend


def _wav_bytes(n_frames=100) -> bytes:
    buf = BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(24000)
        w.writeframes(b"\x00\x00" * n_frames)
    return buf.getvalue()


def make_client(handler, **kw):
    sleeps = []
    kw.setdefault("sleep", sleeps.append)
    backend = VoiceStudioBackend("http://vs.test", timeout_s=5, transport=httpx.MockTransport(handler), **kw)
    return backend, sleeps


def test_check_ok_when_engine_available():
    def handler(req):
        assert req.url.path == "/engines/tts"
        return httpx.Response(200, json={"active": "omnivoice", "backends": [
            {"id": "omnivoice", "available": True, "reason": None}]})
    backend, _ = make_client(handler)
    backend.check("omnivoice")  # does not raise


def test_check_not_running_is_fatal_with_url_in_message():
    def handler(req):
        raise httpx.ConnectError("refused")
    backend, _ = make_client(handler)
    with pytest.raises(VoiceError, match="VoiceStudio is not running at http://vs.test") as exc:
        backend.check("omnivoice")
    assert exc.value.fatal is True
    assert "open the VoiceStudio app" in exc.value.message


def test_check_unknown_engine_is_fatal_and_lists_ids():
    def handler(req):
        return httpx.Response(200, json={"active": "omnivoice", "backends": [
            {"id": "omnivoice", "available": True}, {"id": "other", "available": True}]})
    backend, _ = make_client(handler)
    with pytest.raises(VoiceError, match="omnivoice.*other|other.*omnivoice") as exc:
        backend.check("missing")
    assert exc.value.fatal is True


def test_check_unavailable_engine_is_fatal_with_reason():
    def handler(req):
        return httpx.Response(200, json={"active": "omnivoice", "backends": [
            {"id": "omnivoice", "available": False, "reason": "model not loaded"}]})
    backend, _ = make_client(handler)
    with pytest.raises(VoiceError, match="model not loaded") as exc:
        backend.check("omnivoice")
    assert exc.value.fatal is True


def test_describe_returns_instruct_and_unmatched():
    def handler(req):
        assert req.url.path == "/design/describe"
        import json
        assert json.loads(req.content) == {"description": "old warm man"}
        return httpx.Response(200, json={"instruct": "male, elderly, low pitch", "unmatched": ["warm"]})
    backend, _ = make_client(handler)
    instruct, unmatched = backend.describe("old warm man")
    assert instruct == "male, elderly, low pitch"
    assert unmatched == ["warm"]


def test_synthesize_sends_exact_fields_and_omits_none(tmp_path):
    ref = tmp_path / "ref.wav"
    ref.write_bytes(b"REFDATA")
    seen = {}

    def handler(req):
        seen["body"] = req.content
        seen["content_type"] = req.headers.get("content-type", "")
        return httpx.Response(200, content=_wav_bytes(), headers={"X-Seed": "42", "X-Audio-Duration": "1.5"})

    backend, _ = make_client(handler)
    synth = backend.synthesize("Hello.", engine="omnivoice", seed=42, language="en",
                                effect_preset="broadcast", instruct="male", ref_audio=ref,
                                ref_text="reference text", duration=2.5)
    body = seen["body"]
    assert b'name="text"' in body and b"Hello." in body
    assert b'name="engine"' in body and b"omnivoice" in body
    assert b'name="effect_preset"' in body and b"broadcast" in body
    assert b'name="seed"' in body and b"42" in body
    assert b'name="language"' in body and b"en" in body
    assert b'name="instruct"' in body and b"male" in body
    assert b'name="ref_text"' in body and b"reference text" in body
    assert b'name="duration"' in body and b"2.5" in body
    assert b'name="ref_audio"' in body and b"REFDATA" in body
    assert synth.seed == 42 and synth.duration == 1.5


def test_synthesize_omits_optional_fields_when_none():
    seen = {}

    def handler(req):
        seen["body"] = req.content
        return httpx.Response(200, content=_wav_bytes())

    backend, _ = make_client(handler)
    backend.synthesize("Hi.", engine="omnivoice", seed=None, language=None, effect_preset="raw")
    body = seen["body"]
    assert b'name="seed"' not in body
    assert b'name="language"' not in body
    assert b'name="instruct"' not in body
    assert b'name="ref_audio"' not in body
    assert b'name="ref_text"' not in body
    assert b'name="duration"' not in body


def test_synthesize_parses_headers_with_no_seed_or_duration():
    def handler(req):
        return httpx.Response(200, content=_wav_bytes())
    backend, _ = make_client(handler)
    synth = backend.synthesize("Hi.", engine="omnivoice", seed=None, language=None, effect_preset="raw")
    assert synth.seed is None
    assert synth.duration is None
    assert synth.dropped is False
    assert synth.dropped_text == ""


def test_synthesize_malformed_seed_header_falls_back_to_none():
    def handler(req):
        return httpx.Response(200, content=_wav_bytes(), headers={"X-Seed": "abc"})
    backend, _ = make_client(handler)
    synth = backend.synthesize("Hi.", engine="omnivoice", seed=None, language=None, effect_preset="raw")
    assert synth.seed is None
    assert synth.wav.startswith(b"RIFF")


def test_synthesize_malformed_duration_header_falls_back_to_none():
    def handler(req):
        return httpx.Response(200, content=_wav_bytes(), headers={"X-Audio-Duration": "n/a"})
    backend, _ = make_client(handler)
    synth = backend.synthesize("Hi.", engine="omnivoice", seed=None, language=None, effect_preset="raw")
    assert synth.duration is None
    assert synth.wav.startswith(b"RIFF")


def test_synthesize_dropped_text_headers():
    def handler(req):
        return httpx.Response(200, content=_wav_bytes(), headers={
            "X-OmniVoice-Dropped-Chunks": "2", "X-OmniVoice-Dropped-Text": "skipped words"})
    backend, _ = make_client(handler)
    synth = backend.synthesize("Hi.", engine="omnivoice", seed=None, language=None, effect_preset="raw")
    assert synth.dropped is True
    assert synth.dropped_text == "skipped words"


def test_synthesize_dropped_chunks_zero_is_not_dropped():
    def handler(req):
        return httpx.Response(200, content=_wav_bytes(), headers={"X-OmniVoice-Dropped-Chunks": "0"})
    backend, _ = make_client(handler)
    synth = backend.synthesize("Hi.", engine="omnivoice", seed=None, language=None, effect_preset="raw")
    assert synth.dropped is False


def test_synthesize_non_riff_body_raises():
    def handler(req):
        return httpx.Response(200, content=b"not audio")
    backend, _ = make_client(handler)
    with pytest.raises(VoiceError, match="no audio"):
        backend.synthesize("Hi.", engine="omnivoice", seed=None, language=None, effect_preset="raw")


def test_synthesize_retries_on_503_then_succeeds():
    calls = {"n": 0}

    def handler(req):
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(503, headers={"Retry-After": "7"}, json={"detail": "busy"})
        return httpx.Response(200, content=_wav_bytes())

    backend, sleeps = make_client(handler)
    synth = backend.synthesize("Hi.", engine="omnivoice", seed=None, language=None, effect_preset="raw")
    assert calls["n"] == 2
    assert sleeps == [7.0]
    assert synth.wav.startswith(b"RIFF")


def test_synthesize_503_forever_errors_after_max_retries():
    calls = {"n": 0}

    def handler(req):
        calls["n"] += 1
        return httpx.Response(503, headers={"Retry-After": "1"}, json={"detail": "busy"})

    backend, sleeps = make_client(handler, max_busy_retries=6)
    with pytest.raises(VoiceError, match="busy"):
        backend.synthesize("Hi.", engine="omnivoice", seed=None, language=None, effect_preset="raw")
    assert calls["n"] == 7  # 1 initial + 6 retries
    assert sleeps == [1.0] * 6


def test_synthesize_429_uses_default_retry_after_of_10():
    calls = {"n": 0}

    def handler(req):
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, json={"detail": "rate limited"})
        return httpx.Response(200, content=_wav_bytes())

    backend, sleeps = make_client(handler)
    backend.synthesize("Hi.", engine="omnivoice", seed=None, language=None, effect_preset="raw")
    assert sleeps == [10.0]


def test_synthesize_http_date_retry_after_falls_back_to_default():
    calls = {"n": 0}

    def handler(req):
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(503, headers={"Retry-After": "Wed, 21 Oct 2026 07:28:00 GMT"},
                                   json={"detail": "busy"})
        return httpx.Response(200, content=_wav_bytes())

    backend, sleeps = make_client(handler)
    synth = backend.synthesize("Hi.", engine="omnivoice", seed=None, language=None, effect_preset="raw")
    assert sleeps == [10.0]
    assert synth.wav.startswith(b"RIFF")


def test_synthesize_huge_retry_after_is_capped_at_60s():
    calls = {"n": 0}

    def handler(req):
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(503, headers={"Retry-After": "99999"}, json={"detail": "busy"})
        return httpx.Response(200, content=_wav_bytes())

    backend, sleeps = make_client(handler)
    backend.synthesize("Hi.", engine="omnivoice", seed=None, language=None, effect_preset="raw")
    assert sleeps == [60.0]


def test_synthesize_422_surfaces_json_detail():
    def handler(req):
        return httpx.Response(422, json={"detail": "text field is required"})
    backend, _ = make_client(handler)
    with pytest.raises(VoiceError, match="text field is required"):
        backend.synthesize("Hi.", engine="omnivoice", seed=None, language=None, effect_preset="raw")


def test_synthesize_error_falls_back_to_body_text_when_not_json():
    def handler(req):
        return httpx.Response(500, content=b"<html>server exploded with a very long message</html>")
    backend, _ = make_client(handler)
    with pytest.raises(VoiceError, match="server exploded"):
        backend.synthesize("Hi.", engine="omnivoice", seed=None, language=None, effect_preset="raw")


def test_synthesize_timeout_raises_not_fatal():
    def handler(req):
        raise httpx.ReadTimeout("slow")
    backend, _ = make_client(handler)
    with pytest.raises(VoiceError, match="timed out") as exc:
        backend.synthesize("Hi.", engine="omnivoice", seed=None, language=None, effect_preset="raw")
    assert exc.value.fatal is False


def test_synthesize_connection_error_after_preflight_is_fatal():
    def handler(req):
        raise httpx.ConnectError("dropped")
    backend, _ = make_client(handler)
    with pytest.raises(VoiceError, match="VoiceStudio is not running") as exc:
        backend.synthesize("Hi.", engine="omnivoice", seed=None, language=None, effect_preset="raw")
    assert exc.value.fatal is True


def test_synthesize_opens_ref_audio_in_a_with_block_and_closes_it(tmp_path):
    ref = tmp_path / "ref.wav"
    ref.write_bytes(b"REFDATA")
    opened = []

    real_open = open

    def tracking_open(path, mode="r", *a, **kw):
        f = real_open(path, mode, *a, **kw)
        if str(path) == str(ref):
            opened.append(f)
        return f

    def handler(req):
        return httpx.Response(200, content=_wav_bytes())

    backend, _ = make_client(handler)
    import builtins
    orig = builtins.open
    builtins.open = tracking_open
    try:
        backend.synthesize("Hi.", engine="omnivoice", seed=None, language=None,
                            effect_preset="raw", ref_audio=ref)
    finally:
        builtins.open = orig
    assert opened and opened[0].closed


def test_transcribe_sends_file_and_language_and_parses_text(tmp_path):
    wav_path = tmp_path / "take.wav"
    wav_path.write_bytes(_wav_bytes())
    seen = {}

    def handler(req):
        seen["body"] = req.content
        assert req.url.path == "/v1/audio/transcriptions"
        return httpx.Response(200, json={"text": "Go on, follow it to the bend."})

    backend, _ = make_client(handler)
    text = backend.transcribe(wav_path, language="en")
    assert text == "Go on, follow it to the bend."
    body = seen["body"]
    assert b'name="response_format"' in body and b"json" in body
    assert b'name="language"' in body and b"en" in body
    assert b'name="file"' in body


def test_transcribe_omits_language_when_none(tmp_path):
    wav_path = tmp_path / "take.wav"
    wav_path.write_bytes(_wav_bytes())
    seen = {}

    def handler(req):
        seen["body"] = req.content
        return httpx.Response(200, json={"text": "hi"})

    backend, _ = make_client(handler)
    backend.transcribe(wav_path, language=None)
    assert b'name="language"' not in seen["body"]


# --- a malformed 200 reply is a VoiceError, never a crash ------------------------------------

def _reply(body):
    """A handler returning a 200 with `body`: raw bytes are sent as-is, anything else as JSON."""
    def handler(req):
        if isinstance(body, bytes):
            return httpx.Response(200, content=body)
        return httpx.Response(200, json=body)
    return handler


@pytest.mark.parametrize("body", [
    b"<html>not json</html>",
    ["omnivoice"],
    {"backends": "omnivoice"},
    {"backends": [{"available": True}]},
    {"backends": ["omnivoice"]},
])
def test_check_unexpected_reply_is_a_fatal_voice_error(body):
    backend, _ = make_client(_reply(body))
    with pytest.raises(VoiceError, match="VoiceStudio returned an unexpected reply: ") as exc:
        backend.check("omnivoice")
    assert exc.value.fatal is True


@pytest.mark.parametrize("body", [
    b"not json",
    {"unmatched": []},
    {"instruct": 3},
    {"instruct": "male", "unmatched": "warm"},
    {"instruct": "male", "unmatched": [1]},
    "male",
])
def test_describe_unexpected_reply_is_a_non_fatal_voice_error(body):
    backend, _ = make_client(_reply(body))
    with pytest.raises(VoiceError, match="VoiceStudio returned an unexpected reply: ") as exc:
        backend.describe("old man")
    assert exc.value.fatal is False


@pytest.mark.parametrize("body", [b"not json", {}, {"text": None}, ["hello"]])
def test_transcribe_unexpected_reply_is_a_non_fatal_voice_error(tmp_path, body):
    wav = tmp_path / "take.wav"
    wav.write_bytes(_wav_bytes())
    backend, _ = make_client(_reply(body))
    with pytest.raises(VoiceError, match="VoiceStudio returned an unexpected reply: ") as exc:
        backend.transcribe(wav)
    assert exc.value.fatal is False


def test_describe_sends_only_the_leading_sentence():
    seen = {}

    def handler(req):
        seen["body"] = req.content
        return httpx.Response(200, json={"instruct": "male", "unmatched": []})
    backend, _ = make_client(handler)
    backend.describe("A deep voice. Slow and dry.")
    assert json.loads(seen["body"]) == {"description": "A deep voice"}


def test_prefix_is_stripped_for_check_and_synthesize():
    seen = {}

    def handler(req):
        if req.url.path == "/engines/tts":
            return httpx.Response(200, json={"backends": [{"id": "omnivoice", "available": True}]})
        seen["body"] = req.content
        return httpx.Response(200, content=_wav_bytes())
    backend, _ = make_client(handler)
    backend.check("voicestudio:omnivoice")                             # would be 'no engine' unstripped
    backend.synthesize("Hi.", engine="voicestudio:omnivoice", seed=None, language=None, effect_preset="raw")
    assert b"engine=omnivoice&" in seen["body"]


def test_describe_sends_the_whole_description_when_it_has_no_sentence_break():
    seen = {}

    def handler(req):
        seen["body"] = req.content
        return httpx.Response(200, json={"instruct": "male", "unmatched": []})
    backend, _ = make_client(handler)
    backend.describe("a deep voice with no break")
    assert json.loads(seen["body"]) == {"description": "a deep voice with no break"}
