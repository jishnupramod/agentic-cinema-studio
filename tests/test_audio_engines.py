import pytest

from filmkit.audio.backend import FakeVoiceBackend
from filmkit.audio.engines import (QWEN3, Engine, RoutingVoiceBackend, canonical_engine, engine_licence,
                                   make_voice_backend, parse_engine)
from filmkit.models import AudioConfig


def test_qwen3():
    assert parse_engine("qwen3") == Engine("qwen3", None)
    assert canonical_engine(" Qwen3 ") == "qwen3"


def test_voicestudio_prefix_and_bare_ids_mean_voicestudio():
    assert parse_engine("voicestudio:omnivoice") == Engine("voicestudio", "omnivoice")
    assert parse_engine("omnivoice") == Engine("voicestudio", "omnivoice")       # every existing project
    assert canonical_engine("omnivoice") == "voicestudio:omnivoice"
    assert canonical_engine("voicestudio:omnivoice") == "voicestudio:omnivoice"


@pytest.mark.parametrize("bad", ["", "  ", "voicestudio:", "voicestudio: "])
def test_empty_engine_is_refused(bad):
    with pytest.raises(ValueError):
        parse_engine(bad)


def test_licences():
    assert engine_licence("qwen3").kind == "commercial"
    assert "Apache-2.0" in engine_licence("qwen3").text
    for e in ("omnivoice", "voicestudio:omnivoice", "voicestudio:omnivoice-gguf"):
        lic = engine_licence(e)
        assert lic.kind == "noncommercial" and "CC-BY-NC" in lic.text
    lic = engine_licence("voicestudio:cosyvoice")
    assert lic.kind == "unknown" and "check" in lic.text


def test_new_defaults():
    a = AudioConfig()
    assert a.engine == QWEN3 and a.runtime == "~/qwen3-voice"
    assert AudioConfig(engine="omnivoice").engine == "omnivoice"      # old story.yaml / film.yaml still load


def routed(engine="qwen3"):
    q, v = FakeVoiceBackend(), FakeVoiceBackend()
    r = RoutingVoiceBackend(AudioConfig(engine=engine), make_qwen3=lambda: q, make_voicestudio=lambda: v)
    return r, q, v


def test_routing_by_engine():
    r, q, v = routed("qwen3")
    r.synthesize("a", engine="qwen3", seed=1)
    r.synthesize("b", engine="voicestudio:omnivoice", seed=1)
    r.synthesize("c", engine="omnivoice", seed=1)                     # a bare legacy id goes to VoiceStudio
    assert [c[1]["text"] for c in q.calls if c[0] == "synthesize"] == ["a"]
    assert [c[1]["text"] for c in v.calls if c[0] == "synthesize"] == ["b", "c"]


def test_check_and_describe_route_by_engine():
    r, q, v = routed("qwen3")
    r.check("voicestudio:omnivoice")
    r.describe("a voice", engine="qwen3")
    r.describe("b voice")                                              # no engine: the project's
    r.describe("c voice", engine="omnivoice")
    assert [c[0] for c in v.calls] == ["check", "describe"]
    assert [c[1]["description"] for c in q.calls if c[0] == "describe"] == ["a voice", "b voice"]


def test_transcribe_follows_the_project_engine(tmp_path):
    r, q, v = routed("omnivoice")
    (tmp_path / "x.wav").write_bytes(b"RIFF")                          # the fake reads the file
    r.transcribe(tmp_path / "x.wav", "en")
    assert any(c[0] == "transcribe" for c in v.calls) and not q.calls


def test_backends_are_built_lazily():
    built = []
    r = RoutingVoiceBackend(AudioConfig(engine="qwen3"),
                            make_qwen3=lambda: built.append("q") or FakeVoiceBackend(),
                            make_voicestudio=lambda: built.append("v") or FakeVoiceBackend())
    r.check("qwen3")
    assert built == ["q"]


def test_close_closes_only_what_was_built_and_has_close():
    closed = []

    class Closable(FakeVoiceBackend):
        def close(self):
            closed.append(1)

    r = RoutingVoiceBackend(AudioConfig(), make_qwen3=Closable, make_voicestudio=FakeVoiceBackend)
    r.close()
    assert closed == []
    r.check("qwen3")
    r.check("omnivoice")                                               # no close(): tolerated
    r.close()
    assert closed == [1]


def test_fake_env(monkeypatch):
    monkeypatch.setenv("FILMKIT_FAKE_VOICE", "1")
    assert isinstance(make_voice_backend(AudioConfig()), FakeVoiceBackend)


def test_real_factory_returns_a_router(monkeypatch):
    monkeypatch.delenv("FILMKIT_FAKE_VOICE", raising=False)
    assert isinstance(make_voice_backend(AudioConfig()), RoutingVoiceBackend)


def test_with_legacy_engine_passes_a_non_mapping_through():
    from filmkit.audio.engines import with_legacy_engine
    assert with_legacy_engine(None) == {"engine": "omnivoice"}
    assert with_legacy_engine({"language": "en"}) == {"language": "en", "engine": "omnivoice"}
    assert with_legacy_engine("qwen3") == "qwen3" and with_legacy_engine(["x"]) == ["x"]


def test_a_non_mapping_audio_block_is_a_clean_project_error(make_project):
    import yaml
    from filmkit.project import ProjectError, load_film
    root = make_project()
    data = yaml.safe_load((root / "film.yaml").read_text())
    data["audio"] = "qwen3"
    (root / "film.yaml").write_text(yaml.safe_dump(data))
    with pytest.raises(ProjectError, match="audio"):
        load_film(root)
