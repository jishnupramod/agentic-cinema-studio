import pytest
from pydantic import ValidationError

from filmkit.audio.takes import (
    DialogueTake,
    dialogue_dir,
    list_dialogue_takes,
    next_dialogue_id,
    read_dialogue_take,
    save_wav,
    write_dialogue_take,
)
from filmkit.project import ProjectError


def _take(**overrides) -> DialogueTake:
    fields = dict(
        take_id="d001", shot_id="s01_sh01", outcome="ok", file="d001.wav",
        speaker="mira", text="Look at that.", engine="omnivoice", voice_hash="abc123",
    )
    fields.update(overrides)
    return DialogueTake(**fields)


def test_dialogue_dir_is_created(make_project):
    root = make_project()
    d = dialogue_dir(root, "s01_sh01")
    assert d.is_dir()
    assert d == root / "takes/s01_sh01/dialogue"


def test_next_dialogue_id_starts_at_d001(make_project):
    root = make_project()
    assert next_dialogue_id(root, "s01_sh01") == "d001"


def test_write_read_round_trip(make_project):
    root = make_project()
    rec = _take()
    write_dialogue_take(root, rec)
    loaded = read_dialogue_take(root, "s01_sh01", "d001")
    assert loaded == rec


def test_read_unknown_take_raises_project_error(make_project):
    root = make_project()
    with pytest.raises(ProjectError, match="d999"):
        read_dialogue_take(root, "s01_sh01", "d999")


def test_list_dialogue_takes_returns_only_sidecars(make_project):
    root = make_project()
    write_dialogue_take(root, _take(take_id="d001"))
    write_dialogue_take(root, _take(take_id="d002"))
    (dialogue_dir(root, "s01_sh01") / "notes.json").write_text("{}")
    takes = list_dialogue_takes(root, "s01_sh01")
    assert [t.take_id for t in takes] == ["d001", "d002"]


def test_list_dialogue_takes_empty_when_no_dir(make_project):
    root = make_project()
    assert list_dialogue_takes(root, "s01_sh01") == []


def test_next_dialogue_id_after_stray_wav_without_json(make_project):
    root = make_project()
    save_wav(dialogue_dir(root, "s01_sh01") / "d001.wav", b"fake-wav-bytes")
    assert next_dialogue_id(root, "s01_sh01") == "d002"


def test_next_dialogue_id_uses_max_plus_one_after_deleting(make_project):
    root = make_project()
    write_dialogue_take(root, _take(take_id="d001"))
    write_dialogue_take(root, _take(take_id="d002"))
    write_dialogue_take(root, _take(take_id="d003"))
    (dialogue_dir(root, "s01_sh01") / "d001.json").unlink()
    assert next_dialogue_id(root, "s01_sh01") == "d004"


def test_save_wav_writes_bytes_via_temp_and_replace(make_project):
    root = make_project()
    path = dialogue_dir(root, "s01_sh01") / "d001.wav"
    save_wav(path, b"hello-wav")
    assert path.read_bytes() == b"hello-wav"
    assert not list(path.parent.glob("*.tmp"))


def test_dialogue_take_defaults():
    rec = _take()
    assert rec.error is None
    assert rec.delivery is None
    assert rec.seed is None
    assert rec.target_duration is None
    assert rec.duration is None
    assert rec.transcript is None
    assert rec.wer is None
    assert rec.verdict is None
    assert rec.reasons == []
    assert rec.elapsed_s is None
    assert rec.created is None


def test_dialogue_take_rejects_bad_take_id():
    with pytest.raises(ValidationError):
        _take(take_id="k001")


def test_dialogue_take_rejects_extra_fields():
    with pytest.raises(ValidationError):
        DialogueTake(take_id="d001", shot_id="s01_sh01", outcome="ok", speaker="mira",
                     text="hi", engine="omnivoice", bogus="nope")


def test_dialogue_take_delivery_defaults():
    rec = _take()
    assert rec.delivery_applied is None
    assert rec.delivery_ignored == []


def test_older_sidecar_without_delivery_fields_loads(make_project):
    root = make_project()
    old = ('{"take_id": "d001", "shot_id": "s01_sh01", "outcome": "ok", "file": "d001.wav", '
           '"speaker": "mira", "text": "Look at that.", "delivery": "whispering", '
           '"engine": "omnivoice", "voice_hash": "abc123", "reasons": []}')
    (dialogue_dir(root, "s01_sh01") / "d001.json").write_text(old)
    rec = read_dialogue_take(root, "s01_sh01", "d001")
    assert rec.delivery == "whispering"
    assert rec.delivery_applied is None and rec.delivery_ignored == []
    assert list_dialogue_takes(root, "s01_sh01") == [rec]


def test_delivery_fields_round_trip(make_project):
    root = make_project()
    rec = _take(delivery="whispering, softly", delivery_applied="whisper",
                delivery_ignored=["softly"])
    write_dialogue_take(root, rec)
    assert read_dialogue_take(root, "s01_sh01", "d001") == rec
