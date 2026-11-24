import json

import pytest
import yaml
import filmkit.audio.voices as voices_module
from filmkit.audio.backend import FakeVoiceBackend, VoiceError
from filmkit.audio.voices import (
    VoiceSpec,
    approve_audition,
    audition,
    draft_voices,
    lines_by_speaker,
    list_auditions,
    load_voice,
    next_audition_id,
    reference_path,
    save_voice,
    transcribe_reference,
    voice_dir,
    voice_hash,
    voice_ready,
    write_voice_if_absent,
)
from filmkit.models import Film
from filmkit.project import Project


def _film(**overrides) -> Film:
    fields = dict(title="Test Film", keyframe_template="fake_image", video_template="fake_video")
    fields.update(overrides)
    return Film(**fields)


# --- load / save --------------------------------------------------------

def test_load_voice_missing_returns_none(make_project):
    root = make_project()
    assert load_voice(root, "mira") is None


def test_save_and_load_round_trip(make_project):
    root = make_project()
    spec = VoiceSpec(description="old man, gravelly", instruct="male, elderly", seed=42)
    save_voice(root, "mira", spec)
    loaded = load_voice(root, "mira")
    assert loaded == spec


def test_save_voice_creates_the_dir(make_project):
    root = make_project()
    assert not voice_dir(root, "mira").exists()
    save_voice(root, "mira", VoiceSpec())
    assert voice_dir(root, "mira").is_dir()


def test_reference_only_loads_as_clone_spec(make_project):
    root = make_project()
    reference_path(root, "mira").parent.mkdir(parents=True)
    reference_path(root, "mira").write_bytes(b"raw-audio-bytes")
    spec = load_voice(root, "mira")
    assert spec == VoiceSpec(source="clone")


def test_write_voice_if_absent_writes_when_missing(make_project):
    root = make_project()
    spec = VoiceSpec(description="first")
    assert write_voice_if_absent(root, "mira", spec) is True
    assert load_voice(root, "mira") == spec


def test_write_voice_if_absent_never_overwrites(make_project):
    root = make_project()
    original = VoiceSpec(description="first")
    save_voice(root, "mira", original)
    path = voice_dir(root, "mira") / "voice.yaml"
    original_bytes = path.read_bytes()

    assert write_voice_if_absent(root, "mira", VoiceSpec(description="second")) is False
    assert path.read_bytes() == original_bytes
    assert load_voice(root, "mira") == original


# --- voice_hash ----------------------------------------------------------

def test_voice_hash_none_when_absent(make_project):
    root = make_project()
    assert voice_hash(root, "mira") is None


def test_voice_hash_changes_with_file_contents(make_project):
    root = make_project()
    ref = reference_path(root, "mira")
    ref.parent.mkdir(parents=True)
    ref.write_bytes(b"version one")
    h1 = voice_hash(root, "mira")
    assert h1 is not None
    ref.write_bytes(b"version two")
    h2 = voice_hash(root, "mira")
    assert h2 != h1


# --- voice_ready -----------------------------------------------------------

def test_voice_ready_no_voice(make_project):
    root = make_project()
    assert voice_ready(root, "mira") == "no voice — run voices draft/audition"


def test_voice_ready_design_not_approved(make_project):
    root = make_project()
    save_voice(root, "mira", VoiceSpec(description="old man"))
    assert voice_ready(root, "mira") == "voice not approved — run voices approve"


def test_voice_ready_design_approved(make_project):
    root = make_project()
    save_voice(root, "mira", VoiceSpec(description="old man", approved="a001"))
    assert voice_ready(root, "mira") is None


def test_voice_ready_clone_needs_ref_text(make_project):
    root = make_project()
    reference_path(root, "mira").parent.mkdir(parents=True)
    reference_path(root, "mira").write_bytes(b"clone-bytes")
    assert voice_ready(root, "mira") == "clone needs ref_text — run voices transcribe"


def test_voice_ready_clone_with_ref_text(make_project):
    root = make_project()
    reference_path(root, "mira").parent.mkdir(parents=True)
    reference_path(root, "mira").write_bytes(b"clone-bytes")
    save_voice(root, "mira", VoiceSpec(source="clone", ref_text="Hello there."))
    assert voice_ready(root, "mira") is None


# --- audition --------------------------------------------------------------

def test_audition_fills_instruct_once_and_saves_it(make_project):
    root = make_project()
    save_voice(root, "mira", VoiceSpec(description="Old man, gravelly"))
    backend = FakeVoiceBackend()

    records, unmatched = audition(root, "mira", backend, _film(), count=2, line="Hello there.")

    assert unmatched == []
    describe_calls = [c for c in backend.calls if c[0] == "describe"]
    assert len(describe_calls) == 1
    assert load_voice(root, "mira").instruct == "old man, gravelly"

    audition(root, "mira", backend, _film(), count=1, line="Another line.")
    describe_calls = [c for c in backend.calls if c[0] == "describe"]
    assert len(describe_calls) == 1  # instruct already set: describe not called again


def test_audition_passes_the_whole_description_and_the_engine_to_describe(make_project):
    # The leading-sentence trim is VoiceStudio's own business now (see test_audio_voicestudio);
    # Qwen3 wants the full description.
    root = make_project()
    save_voice(root, "mira", VoiceSpec(
        description="male, elderly, low pitch, indian accent. He speaks slowly and "
                     "softly with a warm, slightly gravelly and breathy texture."))

    backend = FakeVoiceBackend()
    audition(root, "mira", backend, _film(), count=1, line="Hello there.")

    [(_, call)] = [c for c in backend.calls if c[0] == "describe"]
    assert call["description"] == ("male, elderly, low pitch, indian accent. He speaks slowly and "
                                   "softly with a warm, slightly gravelly and breathy texture.")
    assert call["engine"] == _film().audio.engine


def test_audition_writes_n_wav_and_json_with_distinct_seeds(make_project):
    root = make_project()
    save_voice(root, "mira", VoiceSpec(description="old man", instruct="male, elderly"))
    backend = FakeVoiceBackend()

    records, _ = audition(root, "mira", backend, _film(), count=3, line="Hello there.", seed=100)

    assert [r.audition_id for r in records] == ["a001", "a002", "a003"]
    assert [r.seed for r in records] == [100, 101, 102]
    for r in records:
        wav_path = voice_dir(root, "mira") / "auditions" / r.file
        assert wav_path.exists()
        json_path = voice_dir(root, "mira") / "auditions" / f"{r.audition_id}.json"
        assert json_path.exists()
    assert [r.audition_id for r in list_auditions(root, "mira")] == ["a001", "a002", "a003"]


def test_audition_random_seeds_are_distinct_without_explicit_seed(make_project, monkeypatch):
    root = make_project()
    save_voice(root, "mira", VoiceSpec(description="old man", instruct="male, elderly"))
    backend = FakeVoiceBackend()
    values = iter([11, 22, 33])
    monkeypatch.setattr("filmkit.audio.voices.random.getrandbits", lambda n: next(values))

    records, _ = audition(root, "mira", backend, _film(), count=3, line="Hello there.")
    assert [r.seed for r in records] == [11, 22, 33]


def test_audition_never_touches_reference_wav(make_project):
    root = make_project()
    save_voice(root, "mira", VoiceSpec(description="old man", instruct="male, elderly"))
    backend = FakeVoiceBackend()
    audition(root, "mira", backend, _film(), count=2, line="Hello there.")
    assert not reference_path(root, "mira").exists()


def test_audition_rejects_clone_voice(make_project):
    root = make_project()
    reference_path(root, "mira").parent.mkdir(parents=True)
    reference_path(root, "mira").write_bytes(b"clone-bytes")
    backend = FakeVoiceBackend()
    with pytest.raises(ValueError, match="cloned voice"):
        audition(root, "mira", backend, _film(), count=1, line="Hello there.")


def test_audition_unknown_character_raises_and_creates_nothing(make_project):
    # Defence in depth: the CLI already refuses an unknown character id before calling in
    # here, but a mistyped id must never get this far and create a stray
    # bible/characters/<cid>/voice/... folder for a character that doesn't exist.
    root = make_project()
    with pytest.raises(ValueError, match="not a character"):
        audition(root, "nope", FakeVoiceBackend(), _film(), count=1, line="Hello there.")
    assert not (root / "bible/characters/nope").exists()


def test_audition_passes_none_language_when_auto(make_project):
    root = make_project()
    save_voice(root, "mira", VoiceSpec(description="old man", instruct="male, elderly"))
    backend = FakeVoiceBackend()
    audition(root, "mira", backend, _film(), count=1, line="Hello there.")
    synth_calls = [c for c in backend.calls if c[0] == "synthesize"]
    assert synth_calls[-1][1]["language"] is None


def test_audition_passes_explicit_language(make_project):
    root = make_project()
    save_voice(root, "mira", VoiceSpec(description="old man", instruct="male, elderly", language="fr"))
    backend = FakeVoiceBackend()
    audition(root, "mira", backend, _film(), count=1, line="Bonjour.")
    synth_calls = [c for c in backend.calls if c[0] == "synthesize"]
    assert synth_calls[-1][1]["language"] == "fr"


def test_audition_uses_spec_engine_over_film_default(make_project):
    root = make_project()
    save_voice(root, "mira", VoiceSpec(description="old man", instruct="male, elderly", engine="custom_engine"))
    backend = FakeVoiceBackend()
    audition(root, "mira", backend, _film(), count=1, line="Hello there.")
    synth_calls = [c for c in backend.calls if c[0] == "synthesize"]
    assert synth_calls[-1][1]["engine"] == "custom_engine"


def test_audition_uses_film_effect_preset(make_project):
    root = make_project()
    save_voice(root, "mira", VoiceSpec(description="old man", instruct="male, elderly"))
    backend = FakeVoiceBackend()
    audition(root, "mira", backend, _film(), count=1, line="Hello there.")
    synth_calls = [c for c in backend.calls if c[0] == "synthesize"]
    assert synth_calls[-1][1]["effect_preset"] == "raw"


# --- approve_audition --------------------------------------------------------

def test_approve_audition_copies_bytes_and_records_spec(make_project):
    root = make_project()
    save_voice(root, "mira", VoiceSpec(description="old man", instruct="male, elderly"))
    backend = FakeVoiceBackend()
    records, _ = audition(root, "mira", backend, _film(), count=1, line="Hello there.", seed=7)
    record = records[0]

    spec = approve_audition(root, "mira", record.audition_id)

    audition_bytes = (voice_dir(root, "mira") / "auditions" / record.file).read_bytes()
    assert reference_path(root, "mira").read_bytes() == audition_bytes
    assert spec.seed == record.seed
    assert spec.ref_text == record.text
    assert spec.approved == record.audition_id
    assert spec.source == "design"
    assert load_voice(root, "mira") == spec
    assert not list(reference_path(root, "mira").parent.glob("*.tmp"))


def test_approve_audition_unknown_id_raises(make_project):
    root = make_project()
    save_voice(root, "mira", VoiceSpec(description="old man"))
    with pytest.raises(ValueError, match="a999"):
        approve_audition(root, "mira", "a999")


def test_approve_audition_unknown_character_raises_and_creates_nothing(make_project):
    root = make_project()
    with pytest.raises(ValueError, match="not a character"):
        approve_audition(root, "nope", "a001")
    assert not (root / "bible/characters/nope").exists()


def test_approve_audition_never_uses_a_symlink(make_project):
    root = make_project()
    save_voice(root, "mira", VoiceSpec(description="old man", instruct="male, elderly"))
    backend = FakeVoiceBackend()
    records, _ = audition(root, "mira", backend, _film(), count=1, line="Hello there.")
    approve_audition(root, "mira", records[0].audition_id)
    assert not reference_path(root, "mira").is_symlink()


def test_approve_audition_replaces_reference_before_saving_spec(make_project, monkeypatch):
    root = make_project()
    save_voice(root, "mira", VoiceSpec(description="old man", instruct="male, elderly"))
    backend = FakeVoiceBackend()
    records, _ = audition(root, "mira", backend, _film(), count=1, line="Hello there.", seed=7)
    record = records[0]
    audition_bytes = (voice_dir(root, "mira") / "auditions" / record.file).read_bytes()
    original_save_voice = voices_module.save_voice

    def boom(*args, **kwargs):
        raise RuntimeError("disk full")

    monkeypatch.setattr(voices_module, "save_voice", boom)
    with pytest.raises(RuntimeError, match="disk full"):
        approve_audition(root, "mira", record.audition_id)

    # The reference was replaced even though the spec write failed...
    assert reference_path(root, "mira").read_bytes() == audition_bytes
    # ...so voice.yaml is unchanged (still unapproved) and voice_ready reports it honestly,
    # rather than claiming "ready" for a reference.wav that was never written.
    assert voice_ready(root, "mira") == "voice not approved — run voices approve"
    assert not list(reference_path(root, "mira").parent.glob("*.tmp"))

    monkeypatch.setattr(voices_module, "save_voice", original_save_voice)
    spec = approve_audition(root, "mira", record.audition_id)
    assert spec.approved == record.audition_id
    assert voice_ready(root, "mira") is None


# --- audition transcribe + check --------------------------------------------------

class _TranscribeError(FakeVoiceBackend):
    def transcribe(self, wav, language=None):
        self.calls.append(("transcribe", {"wav": wav, "language": language}))
        raise VoiceError("STT timed out")


class _FatalTranscribeError(FakeVoiceBackend):
    def transcribe(self, wav, language=None):
        raise VoiceError("VoiceStudio went away", fatal=True)


def test_audition_records_pass_verdict_and_zero_wer_for_a_matching_transcript(make_project):
    root = make_project()
    save_voice(root, "mira", VoiceSpec(description="old man", instruct="male, elderly"))
    backend = FakeVoiceBackend()

    records, _ = audition(root, "mira", backend, _film(), count=1, line="Hello there.", seed=1)

    assert records[0].verdict == "pass"
    assert records[0].wer == 0.0
    assert records[0].transcript == "Hello there."
    assert records[0].reasons == []
    loaded = list_auditions(root, "mira")
    assert loaded[0].verdict == "pass"


def test_audition_records_fail_verdict_for_buzz(make_project):
    # Acceptance finding: some attribute combinations make VoiceStudio's OmniVoice voice
    # design produce buzz instead of speech -- transcribed back as (close to) nothing.
    root = make_project()
    save_voice(root, "mira", VoiceSpec(description="female, child, high pitch, indian accent",
                                       instruct="female, child, high pitch, indian accent"))
    backend = FakeVoiceBackend(transcripts={"Hello there.": ["Hello there.", "", "Hello there.", ""]})

    records, _ = audition(root, "mira", backend, _film(), count=4, line="Hello there.", seed=1)

    assert [r.verdict for r in records] == ["pass", "fail", "pass", "fail"]
    assert records[1].reasons  # non-empty: at least the wer reason
    assert records[1].transcript == ""
    loaded = list_auditions(root, "mira")
    assert [r.verdict for r in loaded] == ["pass", "fail", "pass", "fail"]


def test_audition_nonfatal_transcribe_error_leaves_verdict_none_with_reason(make_project):
    root = make_project()
    save_voice(root, "mira", VoiceSpec(description="old man", instruct="male, elderly"))
    backend = _TranscribeError()

    records, _ = audition(root, "mira", backend, _film(), count=1, line="Hello there.", seed=1)

    assert records[0].verdict is None
    assert records[0].transcript is None
    assert records[0].reasons == ["could not check: STT timed out"]


def test_audition_fatal_transcribe_error_propagates(make_project):
    root = make_project()
    save_voice(root, "mira", VoiceSpec(description="old man", instruct="male, elderly"))
    backend = _FatalTranscribeError()

    with pytest.raises(VoiceError, match="VoiceStudio went away"):
        audition(root, "mira", backend, _film(), count=1, line="Hello there.", seed=1)


def test_list_auditions_loads_old_json_without_check_fields(make_project):
    root = make_project()
    d = voice_dir(root, "mira") / "auditions"
    d.mkdir(parents=True)
    old_json = json.dumps({
        "audition_id": "a001", "text": "Hello there.", "instruct": "male, elderly",
        "seed": 1, "engine": "omnivoice", "file": "a001.wav", "duration": 1.2,
        "created": "2024-01-01T00:00:00+00:00",
    })
    (d / "a001.json").write_text(old_json)

    [record] = list_auditions(root, "mira")

    assert record.transcript is None
    assert record.wer is None
    assert record.verdict is None
    assert record.reasons == []


# --- approve_audition and the check --------------------------------------------------

def test_approve_audition_refuses_a_failed_audition(make_project):
    root = make_project()
    save_voice(root, "mira", VoiceSpec(description="old man", instruct="male, elderly"))
    backend = FakeVoiceBackend(transcripts={"Hello there.": ""})
    records, _ = audition(root, "mira", backend, _film(), count=1, line="Hello there.", seed=1)
    assert records[0].verdict == "fail"

    with pytest.raises(ValueError, match="did not pass its check"):
        approve_audition(root, "mira", records[0].audition_id)
    assert not reference_path(root, "mira").exists()


def test_approve_audition_error_message_names_the_id_reasons_and_force(make_project):
    root = make_project()
    save_voice(root, "mira", VoiceSpec(description="old man", instruct="male, elderly"))
    backend = FakeVoiceBackend(transcripts={"Hello there.": ""})
    records, _ = audition(root, "mira", backend, _film(), count=1, line="Hello there.", seed=1)

    with pytest.raises(ValueError) as exc:
        approve_audition(root, "mira", records[0].audition_id)
    message = str(exc.value)
    assert records[0].audition_id in message
    assert records[0].reasons[0] in message
    assert "--force" in message


def test_approve_audition_force_true_approves_a_failed_audition(make_project):
    root = make_project()
    save_voice(root, "mira", VoiceSpec(description="old man", instruct="male, elderly"))
    backend = FakeVoiceBackend(transcripts={"Hello there.": ""})
    records, _ = audition(root, "mira", backend, _film(), count=1, line="Hello there.", seed=1)

    spec = approve_audition(root, "mira", records[0].audition_id, force=True)

    assert spec.approved == records[0].audition_id
    assert reference_path(root, "mira").exists()


def test_approve_audition_allows_an_unchecked_audition(make_project):
    # An older audition (from before this check existed) has verdict=None, not a failure --
    # it's simply unchecked, and approving it is allowed exactly as before.
    root = make_project()
    save_voice(root, "mira", VoiceSpec(description="old man", instruct="male, elderly"))
    backend = _TranscribeError()
    records, _ = audition(root, "mira", backend, _film(), count=1, line="Hello there.", seed=1)
    assert records[0].verdict is None

    spec = approve_audition(root, "mira", records[0].audition_id)

    assert spec.approved == records[0].audition_id
    assert reference_path(root, "mira").exists()


# --- an audition must say its text word for word ------------------------------------
# Acceptance finding: an audition that dropped "Really." (WER 0.1) passed and was approved with the full text as
# ref_text; the clone then said "Really" before every line.

IBM = "IBM started out selling cheese slicers and time clocks. Really."
IBM_DROPPED = "IBM started out selling cheese slicers and time clocks."


def _mismatched_audition(root):
    save_voice(root, "mira", VoiceSpec(description="old man", instruct="male, elderly"))
    backend = FakeVoiceBackend(transcripts={IBM: [IBM_DROPPED]})
    records, _ = audition(root, "mira", backend, _film(), count=1, line=IBM, seed=1)
    return records[0]


def test_audition_that_drops_a_word_needs_you(make_project):
    root = make_project()
    record = _mismatched_audition(root)
    assert record.wer == pytest.approx(0.1)
    assert record.verdict == "fail"
    assert record.reasons == ['words differ from the text: dropped "really"']
    assert list_auditions(root, "mira")[0].verdict == "fail"


def test_approve_refuses_an_audition_that_drops_a_word_unless_forced(make_project):
    root = make_project()
    record = _mismatched_audition(root)
    with pytest.raises(ValueError, match='did not pass its check \\(words differ from the text: dropped "really"\\)'):
        approve_audition(root, "mira", record.audition_id)
    assert not reference_path(root, "mira").exists()
    spec = approve_audition(root, "mira", record.audition_id, force=True)
    assert spec.approved == record.audition_id and reference_path(root, "mira").exists()


def test_word_for_word_audition_passes_and_approves(make_project):
    root = make_project()
    save_voice(root, "mira", VoiceSpec(description="old man", instruct="male, elderly"))
    backend = FakeVoiceBackend(transcripts={IBM: ["ibm started out selling cheese slicers and time clocks, really!"]})
    records, _ = audition(root, "mira", backend, _film(), count=1, line=IBM, seed=1)
    assert records[0].verdict == "pass" and records[0].reasons == []
    assert approve_audition(root, "mira", records[0].audition_id).ref_text == IBM


def test_audition_with_a_misheard_word_passes(make_project):
    # the acceptance run's a001: "IBM" heard as "IBSM" is a transcriber misspelling, not a different recording
    root = make_project()
    save_voice(root, "mira", VoiceSpec(description="old man", instruct="male, elderly"))
    heard = "IBSM started out selling cheese slicers and time clocks, really."
    backend = FakeVoiceBackend(transcripts={IBM: [heard]})
    records, _ = audition(root, "mira", backend, _film(), count=1, line=IBM, seed=1)
    assert records[0].verdict == "pass" and records[0].reasons == [] and records[0].wer == pytest.approx(0.1)
    assert approve_audition(root, "mira", records[0].audition_id).ref_text == IBM


def test_an_older_passing_audition_that_drops_a_word_is_read_as_failed(make_project):
    # an audition checked before this rule was saved as a pass; it is read back with the word check applied
    root = make_project()
    d = voice_dir(root, "mira") / "auditions"
    d.mkdir(parents=True)
    old = {"audition_id": "a004", "text": IBM, "instruct": "", "seed": 1, "engine": "omnivoice", "file": "a004.wav",
           "duration": 3.0, "created": "2026-10-03T00:00:00+00:00", "transcript": IBM_DROPPED, "wer": 0.1,
           "verdict": "pass", "reasons": []}
    (d / "a004.json").write_text(json.dumps(old))
    (d / "a004.wav").write_bytes(b"RIFF")
    [record] = list_auditions(root, "mira")
    assert record.verdict == "fail" and record.reasons == ['words differ from the text: dropped "really"']
    with pytest.raises(ValueError, match="did not pass its check"):
        approve_audition(root, "mira", "a004")


# --- transcribe_reference ----------------------------------------------------

def test_transcribe_reference_fills_ref_text(make_project):
    root = make_project()
    backend = FakeVoiceBackend()
    synth = backend.synthesize("Hello there, stranger.", engine="omnivoice", seed=1,
                                language=None, effect_preset="raw")
    reference_path(root, "mira").parent.mkdir(parents=True)
    reference_path(root, "mira").write_bytes(synth.wav)

    spec = transcribe_reference(root, "mira", backend, _film())

    assert spec.ref_text == "Hello there, stranger."
    assert spec.source == "clone"
    assert load_voice(root, "mira") == spec


def test_transcribe_reference_missing_wav_raises(make_project):
    root = make_project()
    backend = FakeVoiceBackend()
    with pytest.raises(ValueError, match="mira"):
        transcribe_reference(root, "mira", backend, _film())


def test_transcribe_reference_unknown_character_raises_and_creates_nothing(make_project):
    root = make_project()
    with pytest.raises(ValueError, match="not a character"):
        transcribe_reference(root, "nope", FakeVoiceBackend(), _film())
    assert not (root / "bible/characters/nope").exists()


def test_next_audition_id_starts_at_a001(make_project):
    root = make_project()
    assert next_audition_id(root, "mira") == "a001"


# --- lines_by_speaker ----------------------------------------------------------------


def _set_dialogue(root, dialogue: dict) -> None:
    shots = yaml.safe_load((root / "shots.yaml").read_text())
    for s in shots:
        if s["id"] in dialogue:
            s["dialogue"] = dialogue[s["id"]]
    (root / "shots.yaml").write_text(yaml.safe_dump(shots, sort_keys=False))


def test_lines_by_speaker_groups_parseable_lines_in_shot_order(make_project):
    root = make_project()
    _set_dialogue(root, {
        "s01_sh01": "MIRA: It will reach the sea.",
        "s01_sh02": "TOM: The tide is turning.",
    })
    project = Project.load(root)

    grouped = lines_by_speaker(project)

    assert grouped == {
        "mira": ["It will reach the sea."],
        "tom": ["The tide is turning."],
    }


def test_lines_by_speaker_appends_multiple_lines_for_the_same_speaker_in_shot_order(make_project):
    root = make_project()
    _set_dialogue(root, {
        "s01_sh01": "MIRA: It will reach the sea.",
        "s01_sh02": "MIRA: I have watched it for years.",
    })
    project = Project.load(root)

    grouped = lines_by_speaker(project)

    assert grouped == {"mira": ["It will reach the sea.", "I have watched it for years."]}


def test_lines_by_speaker_skips_shots_with_no_dialogue(make_project):
    root = make_project()
    project = Project.load(root)
    assert lines_by_speaker(project) == {}


def test_lines_by_speaker_skips_unparseable_or_unresolvable_lines(make_project):
    root = make_project()
    _set_dialogue(root, {
        "s01_sh01": "no colon here",              # LineProblem: no speaker
        "s01_sh02": "GHOST: not a real character",  # LineProblem: unknown speaker
        "s02_sh01": "TOM: Still walking.",
    })
    project = Project.load(root)

    grouped = lines_by_speaker(project)

    assert grouped == {"tom": ["Still walking."]}


# --- draft_voices --------------------------------------------------------------------


def test_draft_voices_writes_a_voice_spec_with_the_given_description(make_project):
    root = make_project()
    project = Project.load(root)

    written = draft_voices(project, {"mira": "a warm, young woman"})

    assert written == ["mira"]
    spec = load_voice(root, "mira")
    assert spec.description == "a warm, young woman"
    assert spec.source == "design"
    assert spec.approved is None


def test_draft_voices_writes_one_spec_per_id_and_returns_all_written_ids(make_project):
    root = make_project()
    project = Project.load(root)

    written = draft_voices(project, {"mira": "d1", "tom": "d2"})

    assert written == ["mira", "tom"]
    assert load_voice(root, "mira").description == "d1"
    assert load_voice(root, "tom").description == "d2"


def test_draft_voices_never_overwrites_an_existing_voice_yaml(make_project):
    root = make_project()
    save_voice(root, "mira", VoiceSpec(description="hand-written"))
    project = Project.load(root)

    written = draft_voices(project, {"mira": "drafted", "tom": "d2"})

    assert written == ["tom"]
    assert load_voice(root, "mira").description == "hand-written"
    assert load_voice(root, "tom").description == "d2"


# --- your own recording is never overwritten -------------------------------------------


def _recording(text="Hello there, stranger.") -> bytes:
    """Bytes FakeVoiceBackend can transcribe back to `text` -- stands in for a WAV the
    filmmaker recorded themselves."""
    return FakeVoiceBackend().synthesize(text, engine="omnivoice", seed=1, language=None,
                                         effect_preset="raw").wav


def _drop_recording(root, data: bytes, cid="mira"):
    path = reference_path(root, cid)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def test_recording_dropped_over_a_drafted_voice_becomes_a_clone_and_is_never_overwritten(make_project):
    root = make_project()
    draft_voices(Project.load(root), {"mira": "a warm, young woman"})
    backend = FakeVoiceBackend()
    audition(root, "mira", backend, _film(), count=1, line="Hello there.", seed=1)
    recording = _recording()
    path = _drop_recording(root, recording)

    spec = transcribe_reference(root, "mira", backend, _film())

    assert spec.source == "clone"
    assert spec.ref_text == "Hello there, stranger."
    assert load_voice(root, "mira") == spec
    assert voice_ready(root, "mira") is None
    with pytest.raises(ValueError, match="cloned voice"):
        audition(root, "mira", backend, _film(), count=1, line="Hello there.")
    with pytest.raises(ValueError, match="uses your own recording — set source: design"):
        approve_audition(root, "mira", "a001")
    with pytest.raises(ValueError, match="uses your own recording"):
        approve_audition(root, "mira", "a001", replace_reference=True)
    assert path.read_bytes() == recording


def test_approve_refuses_to_replace_a_recording_over_an_unapproved_design_voice(make_project):
    root = make_project()
    save_voice(root, "mira", VoiceSpec(description="old man", instruct="male, elderly"))
    audition(root, "mira", FakeVoiceBackend(), _film(), count=1, line="Hello there.", seed=1)
    path = _drop_recording(root, b"my own recording")

    with pytest.raises(ValueError) as exc:
        approve_audition(root, "mira", "a001")

    assert str(path) in str(exc.value)
    assert "--replace-reference" in str(exc.value)
    assert path.read_bytes() == b"my own recording"
    assert load_voice(root, "mira").approved is None


def test_approve_refuses_when_the_reference_no_longer_matches_the_approved_audition(make_project):
    root = make_project()
    save_voice(root, "mira", VoiceSpec(description="old man", instruct="male, elderly"))
    audition(root, "mira", FakeVoiceBackend(), _film(), count=2, line="Hello there.", seed=1)
    approve_audition(root, "mira", "a001")
    path = _drop_recording(root, b"my own recording")   # written over the approved a001

    with pytest.raises(ValueError, match="--replace-reference"):
        approve_audition(root, "mira", "a002")

    assert path.read_bytes() == b"my own recording"
    assert load_voice(root, "mira").approved == "a001"


def test_approve_with_replace_reference_replaces_the_recording(make_project):
    root = make_project()
    save_voice(root, "mira", VoiceSpec(description="old man", instruct="male, elderly"))
    records, _ = audition(root, "mira", FakeVoiceBackend(), _film(), count=1, line="Hello there.", seed=1)
    path = _drop_recording(root, b"my own recording")

    spec = approve_audition(root, "mira", "a001", replace_reference=True)

    assert spec.approved == "a001"
    audition_bytes = (voice_dir(root, "mira") / "auditions" / records[0].file).read_bytes()
    assert path.read_bytes() == audition_bytes


def test_approving_a_second_audition_over_the_first_needs_no_flag(make_project):
    root = make_project()
    save_voice(root, "mira", VoiceSpec(description="old man", instruct="male, elderly"))
    records, _ = audition(root, "mira", FakeVoiceBackend(), _film(), count=2, line="Hello there.", seed=1)
    approve_audition(root, "mira", "a001")

    spec = approve_audition(root, "mira", "a002")

    assert spec.approved == "a002"
    a002 = (voice_dir(root, "mira") / "auditions" / records[1].file).read_bytes()
    assert reference_path(root, "mira").read_bytes() == a002


def test_transcribe_refuses_an_approved_audition_reference(make_project):
    root = make_project()
    save_voice(root, "mira", VoiceSpec(description="old man", instruct="male, elderly"))
    backend = FakeVoiceBackend()
    audition(root, "mira", backend, _film(), count=1, line="Hello there.", seed=1)
    approve_audition(root, "mira", "a001")
    before = load_voice(root, "mira")
    backend.calls.clear()  # audition() itself transcribes each candidate to check it

    with pytest.raises(ValueError, match="already known"):
        transcribe_reference(root, "mira", backend, _film())

    assert load_voice(root, "mira") == before
    assert not any(c[0] == "transcribe" for c in backend.calls)


# --- no audition without a description ---------------------------------------------------


def test_audition_without_a_voice_yaml_refuses_and_writes_nothing(make_project):
    root = make_project()
    backend = FakeVoiceBackend()

    with pytest.raises(ValueError, match="no voice description for mira — run voices draft or write voice.yaml"):
        audition(root, "mira", backend, _film(), count=1, line="Hello there.")

    assert backend.calls == []
    assert not voice_dir(root, "mira").exists()
    assert draft_voices(Project.load(root), {"mira": "a warm, young woman"}) == ["mira"]
    assert load_voice(root, "mira").description == "a warm, young woman"


def test_audition_with_an_empty_description_refuses_and_writes_nothing(make_project):
    root = make_project()
    save_voice(root, "mira", VoiceSpec(language="en"))
    yaml_bytes = (voice_dir(root, "mira") / "voice.yaml").read_bytes()
    backend = FakeVoiceBackend()

    with pytest.raises(ValueError, match="no voice description for mira"):
        audition(root, "mira", backend, _film(), count=1, line="Hello there.")

    assert backend.calls == []
    assert (voice_dir(root, "mira") / "voice.yaml").read_bytes() == yaml_bytes
    assert not (voice_dir(root, "mira") / "auditions").exists()


# --- folder-based (_at) functions ---------------------------------------

def test_at_functions_work_on_a_bare_folder(tmp_path):
    from filmkit.audio.voices import (
        VoiceHints, approve_audition_at, audition_at, list_auditions_at, load_voice_at,
        next_audition_id_at, reference_path_at, save_voice_at, transcribe_reference_at,
        voice_hash_at, write_voice_if_absent_at,
    )
    from filmkit.models import AudioConfig

    vdir = tmp_path / "v"
    audio = AudioConfig()
    assert load_voice_at(vdir) is None
    assert voice_hash_at(vdir) is None
    assert write_voice_if_absent_at(vdir, VoiceSpec(description="old man")) is True
    assert write_voice_if_absent_at(vdir, VoiceSpec(description="other")) is False
    assert next_audition_id_at(vdir) == "a001"

    backend = FakeVoiceBackend()
    records, unmatched = audition_at(vdir, "ada", backend, audio, count=2, line="Hello there.", seed=5)
    assert unmatched == []
    assert [r.audition_id for r in records] == ["a001", "a002"]
    assert [r.audition_id for r in list_auditions_at(vdir)] == ["a001", "a002"]
    assert (vdir / "auditions" / "a001.wav").exists()

    spec = approve_audition_at(vdir, "ada", "a001", force=True)
    assert spec.approved == "a001"
    assert reference_path_at(vdir) == vdir / "reference.wav"
    assert reference_path_at(vdir).exists()
    assert voice_hash_at(vdir) is not None
    assert load_voice_at(vdir).approved == "a001"
    save_voice_at(vdir, spec.model_copy(update={"approved": None}))
    assert load_voice_at(vdir).approved is None

    # transcribe on an approved-then-unapproved design voice turns it into a clone
    spec = transcribe_reference_at(vdir, "ada", backend, audio)
    assert spec.source == "clone"
    with pytest.raises(ValueError, match="'ghost' has no reference.wav to transcribe"):
        transcribe_reference_at(tmp_path / "none", "ghost", backend, audio)


def test_at_functions_use_custom_hints_in_messages(tmp_path):
    from filmkit.audio.voices import VoiceHints, approve_audition_at, audition_at
    from filmkit.models import AudioConfig

    vdir = tmp_path / "v"
    hints = VoiceHints(draft="run acs story voices draft", approve="acs story voices approve")
    with pytest.raises(ValueError, match="no voice description for ada — run acs story voices draft"):
        audition_at(vdir, "ada", FakeVoiceBackend(), AudioConfig(), count=1, line="Hi.", hints=hints)

    save_voice(tmp_path, "x", VoiceSpec())  # unrelated; keep helper imports exercised
    from filmkit.audio.voices import save_voice_at
    save_voice_at(vdir, VoiceSpec(description="old man"))
    audition_at(vdir, "ada", FakeVoiceBackend(), AudioConfig(), count=1, line="Hello there.")
    (vdir / "reference.wav").write_bytes(b"own recording")
    with pytest.raises(ValueError) as e:
        approve_audition_at(vdir, "ada", "a001", force=True, hints=hints)
    assert "to replace it anyway: acs story voices approve ada a001 --replace-reference" in str(e.value)


def test_revoice_at_without_a_voice_yaml_does_nothing(tmp_path):
    vdir = tmp_path / "voice"
    vdir.mkdir()
    (vdir / "reference.wav").write_bytes(b"RIFF")   # no voice.yaml
    assert voices_module.revoice_at(vdir, "20261013T000000Z") is False
    assert (vdir / "reference.wav").exists() and not (tmp_path / "voice.prev-20261013T000000Z").exists()
    assert voices_module.revoice_at(tmp_path / "missing", "x") is False


def test_a_repeat_revoice_creates_no_empty_folder_and_stamps_never_collide(tmp_path):
    vdir = tmp_path / "voice"
    (vdir / "auditions").mkdir(parents=True)
    (vdir / "auditions" / "a001.wav").write_bytes(b"x")
    voices_module.save_voice_at(vdir, voices_module.VoiceSpec(description="d", instruct="i", approved="a001"))
    assert voices_module.revoice_at(vdir, "S") is True
    assert voices_module.revoice_at(vdir, "S") is False           # repeat: nothing left to move
    assert sorted(p.name for p in tmp_path.iterdir()) == ["voice", "voice.prev-S"]
    (vdir / "reference.wav").write_bytes(b"y")
    assert voices_module.revoice_at(vdir, "S") is True            # same stamp again: a fresh folder
    assert (tmp_path / "voice.prev-S-2" / "reference.wav").read_bytes() == b"y"
    assert (tmp_path / "voice.prev-S" / "auditions" / "a001.wav").exists()


@pytest.mark.parametrize("audio,want", [(None, "omnivoice"), ({"language": "en"}, "omnivoice"),
                                        ({"engine": "qwen3"}, "qwen3"), ({"engine": "omnivoice"}, "omnivoice")])
def test_a_film_without_an_engine_line_keeps_omnivoice(make_project, audio, want):
    root = make_project()
    film = yaml.safe_load((root / "film.yaml").read_text())
    film.pop("audio", None)
    if audio is not None:
        film["audio"] = audio
    (root / "film.yaml").write_text(yaml.safe_dump(film, sort_keys=False))
    assert Project.load(root).film.audio.engine == want


def test_new_models_still_default_to_qwen3():
    from storykit.models import Story
    assert Film.model_fields["audio"].default_factory().engine == "qwen3"
    assert Story(title="t").voice.engine == "qwen3"


def test_a_new_film_is_written_with_qwen3(tmp_path):
    from filmkit.scaffold import init_project
    init_project(tmp_path / "f")
    assert yaml.safe_load((tmp_path / "f/film.yaml").read_text())["audio"]["engine"] == "qwen3"
    assert Project.load(tmp_path / "f").film.audio.engine == "qwen3"
