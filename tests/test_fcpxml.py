import subprocess
import xml.etree.ElementTree as ET
import yaml
from filmkit.audio.takes import DialogueTake, dialogue_dir, write_dialogue_take
from filmkit.backends.fake import FakeBackend
from filmkit.export.fcpxml import build_fcpxml, write_timeline
from filmkit.pipeline import run_keyframes, run_videos
from filmkit.project import Project
from filmkit.state import approve


def _make_wav(path, seconds, rate=22050):
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi",
         "-i", f"anullsrc=r={rate}:cl=mono", "-t", str(seconds), str(path)],
        check=True)


def _approve_dialogue(root, shot_id, take_id, seconds, rate=22050):
    # Sidecar `duration` is deliberately bogus: FCPXML must measure the WAV with
    # probe_audio, never trust this field.
    wav = dialogue_dir(root, shot_id) / f"{take_id}.wav"
    _make_wav(wav, seconds, rate)
    write_dialogue_take(root, DialogueTake(
        take_id=take_id, shot_id=shot_id, outcome="ok", file=f"{take_id}.wav",
        speaker="mira", text="Look!", engine="omnivoice", duration=999.0))
    shots = yaml.safe_load((root / "shots.yaml").read_text())
    for sh in shots:
        if sh["id"] == shot_id:
            sh.setdefault("approved", {})["dialogue"] = take_id
            sh.setdefault("dialogue", "MIRA: Look!")
    (root / "shots.yaml").write_text(yaml.safe_dump(shots, sort_keys=False))

GOLDEN_ALL_GAPS = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE fcpxml>
<fcpxml version="1.9"><resources><format id="r1" name="FFVideoFormat192p16" frameDuration="1/16s" width="320" height="192" /></resources><library><event name="Test Film"><project name="Test Film"><sequence format="r1" duration="48/16s" tcStart="0s" tcFormat="NDF"><spine><gap name="MISSING s01_sh01" offset="0/16s" start="0s" duration="16/16s"><marker start="0s" duration="1/16s" value="Scene s01" /></gap><gap name="MISSING s01_sh02" offset="16/16s" start="0s" duration="16/16s" /><gap name="MISSING s02_sh01" offset="32/16s" start="0s" duration="16/16s"><marker start="0s" duration="1/16s" value="Scene s02" /></gap></spine></sequence></project></event></library></fcpxml>
"""


def test_all_gaps_matches_golden(make_project):
    assert build_fcpxml(Project.load(make_project())) == GOLDEN_ALL_GAPS


def test_clips_then_gap_with_frame_accurate_offsets(make_project):
    p, b = Project.load(make_project()), FakeBackend()
    q = lambda *a: None
    run_keyframes(p, b, log=q)
    approve(p, "s01_sh01", "k001"); approve(p, "s01_sh02", "k001")
    run_videos(p, b, log=q)
    approve(p, "s01_sh01", "v001"); approve(p, "s01_sh02", "v001")
    path = write_timeline(p)
    assert path == p.root / "export/timeline.fcpxml"
    root = ET.fromstring(path.read_text().split("<!DOCTYPE fcpxml>\n")[1])
    spine = list(root.find(".//spine"))
    assert [e.tag for e in spine] == ["asset-clip", "asset-clip", "gap"]
    assert [e.get("offset") for e in spine] == ["0/16s", "17/16s", "34/16s"]
    assert [e.get("duration") for e in spine] == ["17/16s", "17/16s", "16/16s"]
    assert [e.get("name") for e in spine] == ["s01_sh01", "s01_sh02", "MISSING s02_sh01"]
    assert root.find(".//sequence").get("duration") == "50/16s"
    assets = root.findall(".//asset")
    assert len(assets) == 2 and assets[0].get("duration") == "17/16s"
    src = assets[0].find("media-rep").get("src")
    assert src.startswith("file:///") and src.endswith("/takes/s01_sh01/video/v001.mp4")
    assert spine[0].find("marker").get("value") == "Scene s01"
    assert spine[1].find("marker") is None
    assert spine[2].find("marker").get("value") == "Scene s02"


def test_note_element_for_shot_with_dialogue_comes_before_marker(make_project):
    root = make_project()
    shots = yaml.safe_load((root / "shots.yaml").read_text())
    shots[0]["dialogue"] = "MIRA: Look!"
    (root / "shots.yaml").write_text(yaml.safe_dump(shots, sort_keys=False))

    xml_str = build_fcpxml(Project.load(root))
    root_el = ET.fromstring(xml_str.split("<!DOCTYPE fcpxml>\n")[1])
    spine = list(root_el.find(".//spine"))

    first = list(spine[0])
    assert [e.tag for e in first] == ["note", "marker"]
    assert first[0].text == "MIRA: Look!"

    # shots without dialogue get no <note> at all
    assert spine[1].find("note") is None
    assert spine[2].find("note") is None


def test_no_dialogue_asset_when_nothing_approved(make_project):
    xml_str = build_fcpxml(Project.load(make_project()))
    root_el = ET.fromstring(xml_str.split("<!DOCTYPE fcpxml>\n")[1])
    assert root_el.findall(".//asset") == []
    for item in root_el.find(".//spine"):
        assert not any(c.tag == "asset-clip" for c in item)


def test_dialogue_lane_on_video_shot(make_project):
    root = make_project()
    _approve_dialogue(root, "s01_sh01", "d001", seconds=0.5, rate=22050)
    p, b = Project.load(root), FakeBackend()
    q = lambda *a: None
    run_keyframes(p, b, log=q)
    approve(p, "s01_sh01", "k001")
    run_videos(p, b, log=q)
    approve(p, "s01_sh01", "v001")

    xml_str = build_fcpxml(Project.load(root))
    root_el = ET.fromstring(xml_str.split("<!DOCTYPE fcpxml>\n")[1])
    spine = list(root_el.find(".//spine"))
    item = spine[0]
    assert item.tag == "asset-clip" and item.get("name") == "s01_sh01"

    children = list(item)
    assert [c.tag for c in children] == ["note", "asset-clip", "marker"]
    dlg = children[1]
    assert dlg.get("ref") == "d1"
    assert dlg.get("lane") == "-1"
    assert dlg.get("offset") == item.get("start") == "0s"
    assert dlg.get("start") == "0s"
    assert dlg.get("duration") == "8/16s"  # ceil(0.5s * 16fps) = 8, not the bogus sidecar duration
    assert dlg.get("audioRole") == "dialogue"

    asset = root_el.find(".//asset[@id='d1']")
    assert asset is not None and asset is not root_el.find(".//asset[@id='a1']")
    assert asset.get("name") == "d001 s01_sh01"
    assert asset.get("start") == "0s"
    assert asset.get("duration") == "8/16s"
    assert asset.get("hasAudio") == "1"
    assert asset.get("audioSources") == "1"
    assert asset.get("audioChannels") == "1"
    assert asset.get("audioRate") == "22050"
    src = asset.find("media-rep").get("src")
    assert src.startswith("file:///") and src.endswith("/takes/s01_sh01/dialogue/d001.wav")


def test_dialogue_lane_on_gap_shot(make_project):
    root = make_project()
    _approve_dialogue(root, "s01_sh02", "d001", seconds=0.25, rate=24000)

    xml_str = build_fcpxml(Project.load(root))
    root_el = ET.fromstring(xml_str.split("<!DOCTYPE fcpxml>\n")[1])
    spine = list(root_el.find(".//spine"))
    item = spine[1]
    assert item.tag == "gap" and item.get("name") == "MISSING s01_sh02"

    children = list(item)
    assert [c.tag for c in children] == ["note", "asset-clip"]
    dlg = children[1]
    assert dlg.get("ref") == "d2"
    assert dlg.get("lane") == "-1"
    assert dlg.get("offset") == item.get("start") == "0s"
    assert dlg.get("duration") == "4/16s"  # ceil(0.25s * 16fps) = 4
    assert dlg.get("audioRole") == "dialogue"

    asset = root_el.find(".//asset[@id='d2']")
    assert asset.get("audioRate") == "24000"


def test_note_dialogue_clip_and_marker_order(make_project):
    root = make_project()
    shots = yaml.safe_load((root / "shots.yaml").read_text())
    shots[0]["dialogue"] = "MIRA: Look!"
    (root / "shots.yaml").write_text(yaml.safe_dump(shots, sort_keys=False))
    _approve_dialogue(root, "s01_sh01", "d001", seconds=0.5, rate=22050)

    xml_str = build_fcpxml(Project.load(root))
    root_el = ET.fromstring(xml_str.split("<!DOCTYPE fcpxml>\n")[1])
    item = list(root_el.find(".//spine"))[0]
    assert [c.tag for c in item] == ["note", "asset-clip", "marker"]


def test_dialogue_skipped_when_wav_missing(make_project):
    root = make_project()
    write_dialogue_take(root, DialogueTake(
        take_id="d001", shot_id="s01_sh01", outcome="ok", file="d001.wav",
        speaker="mira", text="Look!", engine="omnivoice"))
    shots = yaml.safe_load((root / "shots.yaml").read_text())
    shots[0].setdefault("approved", {})["dialogue"] = "d001"
    (root / "shots.yaml").write_text(yaml.safe_dump(shots, sort_keys=False))

    xml_str = build_fcpxml(Project.load(root))
    root_el = ET.fromstring(xml_str.split("<!DOCTYPE fcpxml>\n")[1])
    spine = list(root_el.find(".//spine"))
    assert not any(c.tag == "asset-clip" for c in spine[0])
    assert root_el.findall(".//asset") == []


def test_removed_line_exports_no_dialogue(make_project):
    root = make_project()
    _approve_dialogue(root, "s01_sh02", "d001", seconds=0.25, rate=24000)
    p = Project.load(root)
    p.update_shot("s01_sh02", lambda s: setattr(s, "dialogue", None))
    p = Project.load(root)
    assert p.shot("s01_sh02").approved.dialogue == "d001"
    root_el = ET.fromstring(build_fcpxml(p).split("<!DOCTYPE fcpxml>\n")[1])
    assert root_el.findall(".//asset") == []
    assert root_el.findall(".//asset-clip") == []
