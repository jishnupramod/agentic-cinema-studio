import threading
import time

import pytest
import yaml

from filmkit import edit as ed
from filmkit.editcore import EditBroken, EditConflict, EditInvalid
from filmkit.project import Project, ProjectError, file_lock

from .conftest import approve_videos


def _shot(root, sid="s01_sh01"):
    return next(s for s in yaml.safe_load((root / "shots.yaml").read_text()) if s["id"] == sid)


def test_edit_shot_action_reports_effects(make_project):
    root = make_project()
    p = approve_videos(root, ["s01_sh01"])
    before = _shot(root)
    r = ed.edit_shot(p, "s01_sh01", {"action": "Mira waves"}, {"action": "Mira looks out of the window"})
    assert r.changed == ["action"]
    assert "s01_sh01: keyframe is now stale (action or camera changed)" in r.effects
    after = _shot(root)
    assert after["action"] == "Mira waves"
    assert after["status"] == before["status"] and after["approved"] == before["approved"]
    r = ed.edit_shot(p, "s01_sh01", {"action": "Mira looks out of the window"}, {"action": "Mira waves"})
    assert "s01_sh01: keyframe is fresh again" in r.effects


def test_edit_conflict_writes_nothing(make_project):
    root = make_project()
    p = Project.load(root)
    raw = (root / "shots.yaml").read_bytes()
    with pytest.raises(EditConflict) as e:
        ed.edit_shot(p, "s01_sh01", {"action": "new", "camera": "close"}, {"action": "old", "camera": "wide shot"})
    assert e.value.current == {"action": "Mira looks out of the window", "camera": "wide shot"}
    assert (root / "shots.yaml").read_bytes() == raw


def test_noop_edit_writes_nothing(make_project):
    root = make_project()
    p = Project.load(root)
    m = (root / "shots.yaml").stat().st_mtime_ns
    r = ed.edit_shot(p, "s01_sh01", {"camera": "wide shot", "dialogue": ""}, {"camera": "wide shot", "dialogue": None})
    assert (r.changed, r.effects, r.notes) == ([], [], [])
    assert (root / "shots.yaml").stat().st_mtime_ns == m


def test_unknown_path_and_bad_values_are_invalid(make_project):
    p = Project.load(make_project())
    with pytest.raises(EditInvalid) as e:
        ed.edit_shot(p, "s01_sh01", {"status": "approved"}, {"status": "planned"})
    assert e.value.fields == {"status": "can't be edited"}
    for d in (0, 61):
        with pytest.raises(EditInvalid) as e:
            ed.edit_shot(p, "s01_sh01", {"duration": d}, {"duration": 1})
        assert "duration" in e.value.fields
    with pytest.raises(EditInvalid) as e:
        ed.edit_shot(p, "s01_sh01", {"characters": ["ghost"]}, {"characters": ["mira"]})
    assert "characters" in e.value.fields
    with pytest.raises(EditInvalid) as e:
        ed.edit_shot(p, "s01_sh01", {"characters": ["mira", "mira"]}, {"characters": ["mira"]})
    assert "characters" in e.value.fields
    with pytest.raises(EditInvalid) as e:
        ed.edit_shot(p, "s01_sh01", {"location": "nowhere"}, {"location": "lighthouse"})
    assert "location" in e.value.fields
    with pytest.raises(EditInvalid) as e:
        ed.edit_shot(p, "s01_sh01", {"action": ""}, {"action": "Mira looks out of the window"})
    assert "action" in e.value.fields
    with pytest.raises(ProjectError, match="unknown shot 's09'"):
        ed.edit_shot(p, "s09", {"action": "x"}, {"action": "y"})
    assert _shot(p.root)["duration"] == 1


def test_removing_the_speaker_is_rejected(make_project):
    root = make_project()
    p = Project.load(root)
    ed.edit_shot(p, "s01_sh02", {"dialogue": "Tom: hello there"}, {"dialogue": None})
    assert _shot(root, "s01_sh02")["dialogue"] == "Tom: hello there"
    with pytest.raises(EditInvalid) as e:
        ed.edit_shot(p, "s01_sh02", {"characters": ["mira"]}, {"characters": ["mira", "tom"]})
    assert "dialogue" in e.value.fields and "not in this shot" in e.value.fields["dialogue"]
    with pytest.raises(EditInvalid) as e:
        ed.edit_shot(p, "s01_sh02", {"dialogue": "no speaker"}, {"dialogue": "Tom: hello there"})
    assert "dialogue" in e.value.fields
    assert _shot(root, "s01_sh02")["characters"] == ["mira", "tom"]
    r = ed.edit_shot(p, "s01_sh02", {"dialogue": ""}, {"dialogue": "Tom: hello there"})
    assert r.changed == ["dialogue"] and _shot(root, "s01_sh02")["dialogue"] is None


def test_edit_character_tokens_notes_sheet(make_project):
    root = make_project()
    p = Project.load(root)
    r = ed.edit_character(p, "mira", {"tokens": "Mira, blue scarf"}, {"tokens": "Mira, girl with red scarf"})
    assert r.changed == ["tokens"] and r.notes == []
    data = yaml.safe_load((root / "bible/characters/mira/character.yaml").read_text())
    assert data == {"name": "Mira", "tokens": "Mira, blue scarf"}
    sheets = root / "bible/characters/mira/sheets"
    sheets.mkdir()
    (sheets / "approved.json").write_text('{"take_id": "s001", "approved": "2026-01-01T00:00:00+00:00"}')
    from filmkit.sheets import Subject, read_approval
    assert read_approval(p, Subject("character", "mira")) is not None
    r = ed.edit_character(p, "mira", {"tokens": "Mira, green scarf"}, {"tokens": "Mira, blue scarf"})
    assert r.notes == ["Mira's reference sheet was drawn from the old tokens — redraw it in Cast if it no longer matches"]
    r = ed.edit_character(p, "mira", {"description": "brave"}, {"description": ""})
    assert r.notes == ["Mira's description feeds voice drafting and sheet picking; nothing is redone"]
    with pytest.raises(EditInvalid):
        ed.edit_character(p, "mira", {"tokens": ""}, {"tokens": "Mira, green scarf"})
    with pytest.raises(ProjectError, match="unknown character"):
        ed.edit_character(p, "zed", {"tokens": "x"}, {"tokens": "y"})
    r = ed.edit_location(p, "lighthouse", {"tokens": "a tall lighthouse"}, {"tokens": "inside a stone lighthouse"})
    assert r.changed == ["tokens"]


def test_edit_style_negative_stales_keyframes(make_project):
    root = make_project()
    p = approve_videos(root, ["s01_sh01"])
    r = ed.edit_style(p, {"negative": "photo"}, {"negative": "photo, blurry"})
    assert "s01_sh01: keyframe is now stale (style, characters, location or their tokens changed)" in r.effects
    with pytest.raises(EditInvalid):
        ed.edit_style(p, {"preamble": " "}, {"preamble": "flat 2D animation, bold outlines"})
    assert yaml.safe_load((root / "bible/style/style.yaml").read_text())["negative"] == "photo"


def test_edit_sound_cue_prompt_and_span_checks(make_project):
    root = make_project()
    (root / "sound.yaml").write_text(yaml.safe_dump({
        "ambience": [{"id": "a01", "first": "s01_sh01", "last": "s01_sh02", "prompt": "sea wind"}],
        "effects": [{"id": "e01", "shot": "s01_sh02", "at": 0.5, "seconds": 2, "prompt": "door creak"}]},
        sort_keys=False))
    p = Project.load(root)
    r = ed.edit_sound_cue(p, "a01", {"prompt": "gulls"}, {"prompt": "sea wind"})
    assert r.changed == ["prompt"]
    assert yaml.safe_load((root / "sound.yaml").read_text())["ambience"][0]["prompt"] == "gulls"
    with pytest.raises(EditInvalid) as e:
        ed.edit_sound_cue(p, "a01", {"first": "s02_sh01"}, {"first": "s01_sh01"})
    assert e.value.fields == {"last": "comes before first"}
    with pytest.raises(EditInvalid) as e:
        ed.edit_sound_cue(p, "a01", {"last": "s99"}, {"last": "s01_sh02"})
    assert "last" in e.value.fields
    with pytest.raises(EditInvalid) as e:
        ed.edit_sound_cue(p, "e01", {"seconds": 11}, {"seconds": 2})
    assert "seconds" in e.value.fields
    with pytest.raises(EditInvalid) as e:
        ed.edit_sound_cue(p, "e01", {"first": "s01_sh01"}, {"first": None})
    assert e.value.fields == {"first": "can't be edited"}
    with pytest.raises(EditInvalid) as e:
        ed.edit_sound_cue(p, "e01", {"shot": "gone"}, {"shot": "s01_sh02"})
    assert "shot" in e.value.fields
    r = ed.edit_sound_cue(p, "e01", {"at": 1, "seconds": 3}, {"at": 0.5, "seconds": 2})
    assert r.changed == ["at", "seconds"]
    with pytest.raises(ProjectError, match="unknown sound cue"):
        ed.edit_sound_cue(p, "a09", {"prompt": "x"}, {"prompt": "y"})


def test_broken_yaml_raises_edit_broken(make_project):
    root = make_project()
    p = Project.load(root)
    (root / "bible/style/style.yaml").write_text("preamble: [oops\n")
    with pytest.raises(EditBroken) as e:
        ed.edit_style(p, {"negative": "x"}, {"negative": "photo, blurry"})
    assert str(e.value).startswith("fix style.yaml first: ")
    (root / "bible/style/style.yaml").write_text("preamble: ok\n")
    (root / "shots.yaml").write_text("- id: [\n")
    with pytest.raises(EditBroken) as e:
        ed.edit_shot(p, "s01_sh01", {"action": "x"}, {"action": "y"})
    assert str(e.value).startswith("fix shots.yaml first: ")


def test_edit_waits_for_the_lock(make_project):
    root = make_project()
    p = Project.load(root)
    held, release, done = threading.Event(), threading.Event(), threading.Event()

    def hold():
        with file_lock(root / "shots.yaml"):
            held.set()
            release.wait(5)

    t = threading.Thread(target=hold)
    t.start()
    held.wait(5)

    def edit():
        ed.edit_shot(p, "s01_sh01", {"camera": "close"}, {"camera": "wide shot"})
        done.set()

    t2 = threading.Thread(target=edit)
    t2.start()
    time.sleep(0.4)
    assert not done.is_set()
    release.set()
    t.join()
    t2.join(5)
    assert done.is_set() and _shot(root)["camera"] == "close"


def _two_ambience(root, last="s01_sh02"):
    (root / "sound.yaml").write_text(yaml.safe_dump({
        "ambience": [{"id": "a01", "first": "s01_sh01", "last": last, "prompt": "sea wind"},
                     {"id": "a02", "first": "s02_sh01", "last": "s02_sh01", "prompt": "rain"}]},
        sort_keys=False))


def test_sound_edit_rejects_overlap_and_writes_nothing(make_project):
    root = make_project()
    _two_ambience(root)
    p = Project.load(root)
    raw = (root / "sound.yaml").read_bytes()
    with pytest.raises(EditInvalid) as e:
        ed.edit_sound_cue(p, "a01", {"last": "s02_sh01"}, {"last": "s01_sh02"})
    assert "overlaps" in str(e.value)
    assert (root / "sound.yaml").read_bytes() == raw


def test_sound_edit_with_a_vanished_shot_does_not_crash(make_project):
    root = make_project()
    _two_ambience(root, last="gone")
    p = Project.load(root)
    r = ed.edit_sound_cue(p, "a01", {"prompt": "gulls"}, {"prompt": "sea wind"})
    assert r.changed == ["prompt"]
    r = ed.edit_sound_cue(p, "a01", {"first": "s01_sh02"}, {"first": "s01_sh01"})
    assert r.changed == ["first"]
    with pytest.raises(EditInvalid):
        ed.edit_sound_cue(p, "a01", {"first": "nope"}, {"first": "s01_sh02"})


def test_sound_edit_needs_the_whole_plan_to_parse(make_project):
    root = make_project()
    (root / "sound.yaml").write_text(yaml.safe_dump({
        "ambience": [{"id": "a01", "first": "s01_sh01", "last": "s01_sh02", "prompt": "wind"}],
        "effects": [{"id": "e01", "shot": "s01_sh02", "seconds": 99, "prompt": "x"}]}, sort_keys=False))
    with pytest.raises(EditBroken):
        ed.edit_sound_cue(Project.load(root), "a01", {"prompt": "gulls"}, {"prompt": "wind"})


def test_film_stale_lists_a_stale_sound_cue(make_project):
    from filmkit.audio.backend import FakeVoiceBackend
    from filmkit.audio.sfx import FakeSoundBackend
    from filmkit.sound.takes import run_sound
    root = make_project()
    (root / "sound.yaml").write_text(yaml.safe_dump({
        "effects": [{"id": "e01", "shot": "s01_sh02", "at": 0.2, "seconds": 2, "prompt": "door creak"}]},
        sort_keys=False))
    p = Project.load(root)
    run_sound(p, FakeSoundBackend(), FakeVoiceBackend())
    assert "e01: sound" not in ed.film_stale(p)
    r = ed.edit_sound_cue(p, "e01", {"prompt": "heavier door"}, {"prompt": "door creak"})
    assert r.effects == ["e01: sound is now stale (prompt or length changed)"]
