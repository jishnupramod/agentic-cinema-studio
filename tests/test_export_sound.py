import xml.etree.ElementTree as ET

import pytest
import yaml

from filmkit.audio.backend import FakeVoiceBackend
from filmkit.audio.sfx import FakeSoundBackend
from filmkit.export.fcpxml import write_timeline_with_sound
from filmkit.project import Project
from filmkit.sound import takes as ft


def _film(make_project, effects):
    p = Project.load(make_project())
    (p.root / "sound.yaml").write_text(yaml.safe_dump({
        "ambience": [{"id": "a01", "first": "s01_sh01", "last": "s02_sh01", "prompt": "sea wind"}],
        "effects": effects}, sort_keys=False))
    ft.run_sound(p, FakeSoundBackend(), FakeVoiceBackend())
    return p


def _xml(path):
    return ET.fromstring(path.read_text().split("<!DOCTYPE fcpxml>\n")[1])


def test_lanes_roles_offsets_and_files(make_project):
    p = _film(make_project, [{"id": "e01", "shot": "s01_sh02", "at": 0.25, "seconds": 2, "prompt": "door"}])
    r = write_timeline_with_sound(p)
    root = _xml(r.path)
    spine = list(root.find(".//spine"))
    amb = spine[0].find("asset-clip[@lane='-2']")
    eff = spine[1].find("asset-clip[@lane='-3']")
    assert amb.get("audioRole") == "effects" and amb.get("offset") == "0s" and amb.get("duration") == "48/16s"
    assert eff.get("audioRole") == "effects" and eff.get("offset") == "4/16s"
    assert (p.root / "export/sound/a01.wav").is_file() and (p.root / "export/sound/e01.wav").is_file()
    assert r.sound.left_out == [] and r.sound.notes == []


def test_clip_past_the_end_is_cut_and_ordered_before_markers(make_project):
    p = _film(make_project, [{"id": "e01", "shot": "s02_sh01", "at": 0.5, "seconds": 3, "prompt": "door"}])
    root = _xml(write_timeline_with_sound(p).path)
    last = list(root.find(".//spine"))[2]
    eff = last.find("asset-clip[@lane='-3']")
    assert eff.get("offset") == "8/16s" and eff.get("duration") == "8/16s"
    tags = [c.tag for c in last]
    assert tags.index("asset-clip") < tags.index("marker")


def test_no_plan_and_sound_off(make_project):
    p = Project.load(make_project())
    r = write_timeline_with_sound(p)
    assert r.sound.notes == ["no sound.yaml — run acs film sound plan"] and r.sound.clips == []
    p.film.sound.enabled = False
    assert write_timeline_with_sound(p).sound is None
