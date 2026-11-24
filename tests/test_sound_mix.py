import pytest
import yaml

from filmkit.audio.backend import FakeVoiceBackend
from filmkit.audio.sfx import FakeSoundBackend
from filmkit.project import Project
from filmkit.sound import takes as ft
from filmkit.sound.mix import SOUND_ABSENT, layout_sound, load_for_mix
from filmkit.timeline import build_film_timeline


def _film(make_project, effects):
    p = Project.load(make_project())
    (p.root / "sound.yaml").write_text(yaml.safe_dump({
        "ambience": [{"id": "a01", "first": "s01_sh01", "last": "s02_sh01", "prompt": "sea wind"}],
        "effects": effects}, sort_keys=False))
    return p


def test_layout_places_cues_and_leaves_out_mistimed(make_project, tmp_path):
    p = _film(make_project, [
        {"id": "e01", "shot": "s01_sh02", "at": 0.25, "seconds": 2, "prompt": "door"},
        {"id": "e02", "shot": "s02_sh01", "video": "v001", "at": 0, "seconds": 2, "prompt": "steps"}])
    p.update_shot("s02_sh01", lambda s: setattr(s.approved, "video", "v002"))
    ft.run_sound(p, FakeSoundBackend(), FakeVoiceBackend())
    plan, note = load_for_mix(p)
    assert note is None
    lay = layout_sound(p, build_film_timeline(p), plan, tmp_path / "w")
    assert [c.cue for c in lay.ambience] == ["a01"] and [c.cue for c in lay.effects] == ["e01"]
    assert lay.effects[0].start == pytest.approx(1.25)
    assert lay.left_out == ["e02"] and "e02: timed against v001" in lay.notes[0]


def test_absent_and_broken_plans(make_project):
    p = Project.load(make_project())
    assert load_for_mix(p) == (None, SOUND_ABSENT)
    (p.root / "sound.yaml").write_text("effects: [{id: e01}]")
    plan, note = load_for_mix(p)
    assert plan is None and note.startswith("sound.yaml has problems")
