import io
import json
from pathlib import Path

import pytest

from filmkit.audio import voice_worker as w


class Stub:
    def __init__(self):
        self.calls = []

    def versions(self):
        return {"mlx-audio": "x"}

    def design(self, text, instruct, language, seed, out):
        self.calls.append(("design", text, instruct, language, seed))
        Path(out).write_bytes(b"RIFF....")
        return 1.25

    def clone(self, text, ref_audio, ref_text, language, seed, out):
        self.calls.append(("clone", text, ref_audio, ref_text, language, seed))
        Path(out).write_bytes(b"RIFF....")
        return 2.5

    def transcribe(self, wav, language):
        self.calls.append(("transcribe", wav, language))
        return "hello"


def test_language_mapping():
    assert w.qwen_language(None) == "auto" and w.qwen_language("auto") == "auto"
    assert w.qwen_language("en") == "english" and w.qwen_language("pt-BR") == "portuguese"
    with pytest.raises(w.Fatal) as e:
        w.qwen_language("hi")
    assert "en, zh, ja, ko, de, fr, ru, pt, es, it" in str(e.value) and "voicestudio:" in str(e.value)


def test_whisper_language_normalises_locale_codes():
    for code in (None, "", "  ", "auto", "AUTO"):
        assert w.whisper_language(code) is None
    assert w.whisper_language("en-US") == "en" and w.whisper_language("pt_BR") == "pt"
    assert w.whisper_language(" FR ") == "fr" and w.whisper_language("hi") == "hi"


def test_models_transcribe_passes_whisper_a_bare_language(monkeypatch):
    import sys
    import types
    seen = []
    fake = types.SimpleNamespace(transcribe=lambda wav, **kw: seen.append(kw) or {"text": " hi "})
    monkeypatch.setitem(sys.modules, "mlx_whisper", fake)
    m = w.Models()
    assert m.transcribe("/a.wav", "en-US") == "hi" and m.transcribe("/a.wav", "auto") == "hi"
    assert seen[0]["language"] == "en" and "language" not in seen[1]


def test_design_writes_out_atomically_and_reports(tmp_path):
    s, out = Stub(), tmp_path / "a.wav"
    r = w.handle({"id": 1, "op": "design", "text": "Hi.", "instruct": "a deep voice", "language": "en",
                  "seed": 7, "out": str(out)}, s)
    assert r == {"id": 1, "ok": True, "out": str(out), "seconds": 1.25, "seed": 7}
    assert out.is_file() and not (tmp_path / "a.wav.part").exists()
    assert s.calls[0] == ("design", "Hi.", "a deep voice", "english", 7)


def test_clone_draws_a_seed_when_none(tmp_path):
    r = w.handle({"id": "x", "op": "clone", "text": "Hi.", "ref_audio": "/r.wav", "ref_text": "Ref.",
                  "language": None, "seed": None, "out": str(tmp_path / "b.wav")}, Stub())
    assert r["ok"] and isinstance(r["seed"], int) and 0 <= r["seed"] < 2 ** 32


def test_transcribe_and_ping():
    assert w.handle({"id": 2, "op": "transcribe", "wav": "/a.wav", "language": "en"}, Stub()) == \
        {"id": 2, "ok": True, "text": "hello"}
    assert w.handle({"id": 3, "op": "ping"}, Stub())["versions"] == {"mlx-audio": "x"}


def test_errors_are_replies_not_crashes(tmp_path):
    bad_lang = w.handle({"id": 4, "op": "design", "text": "Hi.", "instruct": "x", "language": "hi",
                         "seed": 1, "out": str(tmp_path / "c.wav")}, Stub())
    assert bad_lang["ok"] is False and bad_lang["fatal"] is True
    assert w.handle({"id": 5, "op": "dance"}, Stub()) == \
        {"id": 5, "ok": False, "error": "unknown op 'dance'", "fatal": False}
    missing = w.handle({"id": 6, "op": "design", "language": "en"}, Stub())
    assert missing["ok"] is False and missing["fatal"] is False and "text" in missing["error"]

    class Boom(Stub):
        def design(self, *a):
            raise RuntimeError("metal out of memory")
    r = w.handle({"id": 7, "op": "design", "text": "Hi.", "instruct": "x", "language": "en", "seed": 1,
                  "out": str(tmp_path / "d.wav")}, Boom())
    assert r == {"id": 7, "ok": False, "error": "RuntimeError: metal out of memory", "fatal": False}
    assert not (tmp_path / "d.wav.part").exists()


def test_serve_answers_one_line_per_request_and_skips_blank_and_garbage():
    stdin = io.StringIO('{"id": 1, "op": "ping"}\n\nnot json\n{"id": 2, "op": "ping"}\n')
    reply = io.StringIO()
    w.serve(stdin, reply, Stub())
    lines = [json.loads(x) for x in reply.getvalue().splitlines()]
    assert [x.get("id") for x in lines] == [1, None, 2]
    assert lines[1]["ok"] is False and "not a JSON object" in lines[1]["error"]
