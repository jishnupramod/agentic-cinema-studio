import xml.etree.ElementTree as ET
from urllib.parse import unquote, urlparse

import pytest

from storykit.export import fcpxml
from filmkit.audio.sfx import FakeSoundBackend, SoundJob
from storykit.export.clips import SoundClip, export_clips
from storykit.export.fcpxml import build_timeline_xml, write_resolve_export
from storykit.models import Story
from storykit.music.plan import CueSpan
from storykit.project import StoryError
from storykit.sound import plan as sp
from storykit.sound import takes as st
from storykit.render.captions import timeline_cues, to_srt
from storykit.timeline import build_timeline

from .test_encode import fake_story, write_wav  # noqa: F401
from .test_sound_takes import Words


@pytest.fixture(autouse=True)
def tiny_output(monkeypatch):
    monkeypatch.setattr(Story, "output_size", lambda self: (72, 128))


def src_path(uri: str):
    return unquote(urlparse(uri).path)


@pytest.fixture
def built(fake_story, tmp_path):  # noqa: F811
    p = fake_story()
    tl = build_timeline(p)
    clips = export_clips(p, tl, tmp_path / "clips")
    bed = write_wav(tmp_path / "music" / "c01.wav", 30.0)
    spans = [CueSpan("c01", "", 0.0, 2.0), CueSpan("c02", "Part Two", 2.0, tl.total)]
    music = [(spans[0], bed), (spans[1], bed)]
    srt = tmp_path / "captions.srt"
    xml = build_timeline_xml(p, tl, clips, music, srt)
    return p, tl, clips, music, ET.fromstring(xml.split("\n", 2)[2]), xml


def frames(s: str) -> int:
    return 0 if s == "0s" else int(s[:-2].split("/")[0])


def test_header_format_and_spine(built):
    p, tl, clips, music, root, xml = built
    assert xml.startswith('<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE fcpxml>')
    assert root.get("version") == "1.9"
    fmt = root.find("resources/format")
    assert fmt.get("frameDuration") == "1/30s" and (fmt.get("width"), fmt.get("height")) == ("72", "128")
    spine = root.find(".//spine")
    spine_clips = spine.findall("asset-clip")
    assert len(spine_clips) == len(tl.beats)
    for pb, (path, head, length), c in zip(tl.beats, clips, spine_clips):
        assert frames(c.get("offset")) == round(pb.start * 30)
        assert frames(c.get("start")) == round(head * 30)
        assert frames(c.get("duration")) == round(pb.end * 30) - round(pb.start * 30)
    assert frames(root.find(".//sequence").get("duration")) == round(tl.total * 30)


def test_transitions(built):
    p, tl, clips, music, root, xml = built
    tr = root.findall(".//spine/transition")
    assert len(tr) == len(tl.beats) - 1
    cf = round(p.story.timing.crossfade_s * 30)
    for t, pb in zip(tr, tl.beats[1:]):
        assert t.get("name") == "Cross Dissolve" and frames(t.get("duration")) == cf
        assert frames(t.get("offset")) == round(pb.start * 30) - cf // 2
    kinds = [e.tag for e in root.find(".//spine")]
    assert kinds == ["asset-clip", "transition"] * (len(tl.beats) - 1) + ["asset-clip"]


def test_no_transition_without_handles(fake_story, tmp_path):  # noqa: F811
    p = fake_story()
    tl = build_timeline(p)
    clips = [(path, 0.0, tl.beats[i].duration) for i, path in enumerate(tmp_path / f"{i}.mp4" for i in range(4))]
    root = ET.fromstring(build_timeline_xml(p, tl, clips, [], None).split("\n", 2)[2])
    assert root.findall(".//transition") == []


def test_voice_and_music_lanes_and_markers(built):
    p, tl, clips, music, root, xml = built
    spine_clips = root.find(".//spine").findall("asset-clip")
    voice = root.findall(".//asset-clip[@lane='-1']")
    assert len(voice) == sum(1 for pb in tl.beats for ln in pb.lines if ln.file)
    assert all(v.get("audioRole") == "dialogue" for v in voice)
    b2 = spine_clips[1]
    v = b2.find("asset-clip[@lane='-1']")
    ln = tl.beats[1].lines[0]
    assert frames(v.get("offset")) == frames(b2.get("start")) + round((ln.start - tl.beats[1].start) * 30)
    mus = root.findall(".//asset-clip[@lane='-2']")
    assert [m.get("audioRole") for m in mus] == ["music", "music"]
    assert frames(mus[0].get("duration")) == 60
    # c02 is attached to the beat starting at its span (the chapter card, b003)
    assert spine_clips[2].find("asset-clip[@lane='-2']") is mus[1] or mus[1] in list(spine_clips[2])
    markers = root.findall(".//marker")
    assert [m.get("value") for m in markers] == ["Part Two"]
    parent = spine_clips[2]
    kids = [e.tag for e in parent]
    assert kids.index("marker") > max(i for i, k in enumerate(kids) if k == "asset-clip")
    note = spine_clips[1].find("note")
    assert note is not None and "barn" in note.text
    assert [e.tag for e in spine_clips[1]][0] == "note"


def test_music_clips_meet_frame_exactly(fake_story, tmp_path):  # noqa: F811
    p = fake_story()
    tl = build_timeline(p)
    assert tl.total > 3.5
    clips = export_clips(p, tl, tmp_path / "clips")
    bed = write_wav(tmp_path / "bed.wav", 30.0)
    # 1.018 s and 3.036 s: rounding start and length separately would overlap c02 and c03 by a frame
    spans = [CueSpan("c01", "", 0.0, 1.018, last=False), CueSpan("c02", "", 1.018, 3.036, first=False, last=False),
             CueSpan("c03", "", 3.036, tl.total, first=False)]
    root = ET.fromstring(build_timeline_xml(p, tl, clips, [(s, bed) for s in spans], None).split("\n", 2)[2])
    placed = []
    for parent in root.find(".//spine").findall("asset-clip"):
        for m in parent.findall("asset-clip[@lane='-2']"):
            at = frames(parent.get("offset")) + frames(m.get("offset")) - frames(parent.get("start"))
            placed.append((m.get("name"), at, at + frames(m.get("duration"))))
    assert [n for n, _, _ in placed] == ["music c01", "music c02", "music c03"]
    assert [(a, b) for _, a, b in placed] == [(0, 31), (31, 91), (91, round(tl.total * 30))]


def test_sources_are_file_uris_with_odd_paths(fake_story, tmp_path):  # noqa: F811
    p = fake_story()
    odd = tmp_path / "my films é" / "clips"
    tl = build_timeline(p)
    clips = export_clips(p, tl, odd)
    root = ET.fromstring(build_timeline_xml(p, tl, clips, [], None).split("\n", 2)[2])
    reps = root.findall(".//media-rep")
    assert reps
    for r in reps:
        assert r.get("src").startswith("file://") and " " not in r.get("src")
        from pathlib import Path
        assert Path(src_path(r.get("src"))).is_file()


# --- write_resolve_export ----------------------------------------------------------------------------

def with_plan(p):
    (p.root / "music.yaml").write_text(
        "cues:\n- id: c01\n  chapter: Part Two\n  tags: calm\n  bpm: 80\n  key: C major\n", encoding="utf-8")
    return p


def tone_bed(project, tmp_path):
    bed = write_wav(tmp_path / "bed.wav", 30.0, rate=24000)
    return lambda proj, cid, span, cfg: bed


def test_write_resolve_export(fake_story, tmp_path, monkeypatch):  # noqa: F811
    p = with_plan(fake_story(captions="both"))
    monkeypatch.setattr("storykit.export.clips.cue_audio", tone_bed(p, tmp_path))
    (p.export_dir).mkdir(parents=True, exist_ok=True)
    (p.export_dir / "captions.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\nhi\n", encoding="utf-8")
    seen = []
    res = write_resolve_export(p, progress=lambda d, t: seen.append((d, t)))
    folder = p.export_dir / "resolve"
    assert res.folder == folder and res.music_missing == []
    assert (folder / "timeline.fcpxml").is_file() and (folder / "captions.srt").is_file()
    assert (folder / "music" / "c01.wav").is_file() and len(list((folder / "clips").glob("*.mp4"))) == 4
    assert not (p.export_dir / ".resolve.tmp").exists() and not (p.export_dir / ".resolve.old").exists()
    root = ET.parse(folder / "timeline.fcpxml").getroot()
    clip_srcs = [src_path(r.get("src")) for r in root.iter("media-rep") if src_path(r.get("src")).endswith(".mp4")]
    assert clip_srcs and all(__import__("pathlib").Path(s).is_file() for s in clip_srcs)
    assert seen[-1][0] == seen[-1][1]
    # captions come from this export's timeline, not from whatever the last render left in export/
    expected = to_srt(timeline_cues(build_timeline(p), p.story.aspect, include_cards=True))
    assert (folder / "captions.srt").read_text(encoding="utf-8") == expected and "hi\n" not in expected


def test_captions_without_a_render(fake_story):  # noqa: F811
    p = fake_story(music={"enabled": False})
    assert not (p.export_dir / "captions.srt").exists()
    folder = write_resolve_export(p).folder
    srt = (folder / "captions.srt").read_text(encoding="utf-8")
    assert srt.startswith("1\n00:00:") and "-->" in srt


def test_missing_music_is_reported_not_fatal(fake_story, tmp_path, monkeypatch):  # noqa: F811
    p = with_plan(fake_story())
    monkeypatch.setattr("storykit.export.clips.cue_audio", lambda *a, **k: None)
    res = write_resolve_export(p)
    assert res.music_missing == ["c01"]
    root = ET.parse(res.folder / "timeline.fcpxml").getroot()
    assert root.findall(".//asset-clip[@lane='-2']") == []


def test_music_disabled_has_no_music_lane(fake_story):  # noqa: F811
    p = fake_story(music={"enabled": False})
    res = write_resolve_export(p)
    assert res.music_missing == [] and not (res.folder / "music").exists()


def test_failure_leaves_previous_export(fake_story, monkeypatch):  # noqa: F811
    p = fake_story(music={"enabled": False})
    first = write_resolve_export(p).folder
    marker = first / "keep.txt"
    marker.write_text("old")

    def boom(*a, **k):
        raise RuntimeError("boom")

    monkeypatch.setattr(fcpxml, "build_timeline_xml", boom)
    with pytest.raises(RuntimeError):
        write_resolve_export(p)
    assert marker.read_text() == "old" and (first / "timeline.fcpxml").is_file()
    assert not (p.export_dir / ".resolve.tmp").exists()


def test_replaces_previous_export(fake_story):  # noqa: F811
    p = fake_story()
    folder = write_resolve_export(p).folder
    (folder / "stale.txt").write_text("x")
    write_resolve_export(p)
    assert not (folder / "stale.txt").exists() and (folder / "timeline.fcpxml").is_file()


def test_missing_picks_refuse(fake_story):  # noqa: F811
    p = fake_story(picks=False)
    with pytest.raises(StoryError, match="b002"):
        write_resolve_export(p)
    assert not (p.export_dir / "resolve").exists()


def test_sound_lanes_in_the_timeline(fake_story, tmp_path):  # noqa: F811
    p = fake_story()
    tl = build_timeline(p)
    clips = export_clips(p, tl, tmp_path / "clips")
    backend = FakeSoundBackend(tail_s=0)
    amb = backend.generate(SoundJob("a01", 2.0, 1, tmp_path / "a01.wav"))
    eff = backend.generate(SoundJob("e01", 1.0, 1, tmp_path / "e01.wav"))
    sound = [SoundClip("ambience", "a01", 0.5, amb), SoundClip("effect", "e01", 1.0, eff)]
    root = ET.fromstring(build_timeline_xml(p, tl, clips, [], None, sound).split("\n", 2)[2])
    found = {}
    for parent in root.find(".//spine").findall("asset-clip"):
        for m in parent.findall("asset-clip"):
            if m.get("lane") in ("-3", "-4"):
                at = frames(parent.get("offset")) + frames(m.get("offset")) - frames(parent.get("start"))
                found[m.get("name")] = (m.get("lane"), m.get("audioRole"), at)
    assert found == {"ambience a01": ("-3", "effects", 15), "effect e01": ("-4", "effects", 30)}
    ids = {a.get("id") for a in root.find("resources").findall("asset")}
    assert {"x_a01", "x_e01"} <= ids


def test_write_resolve_export_with_sound(fake_story, tmp_path, monkeypatch):  # noqa: F811
    p = fake_story(music={"enabled": False})
    plan = sp.SoundPlan(ambience=[sp.AmbienceCue(id="a01", first="b002", last="b002", prompt="wind")],
                        effects=[sp.EffectCue(id="e01", beat="b002", at=0.2, seconds=1, prompt="knock")])
    sp.write_plan_if_absent(p, plan)
    st.run_sound(p, FakeSoundBackend(), Words(""))
    for cue in plan.cues():
        st.approve_sound(p, cue.id, st.rank(st.candidates(p, cue))[0].take_id)
    res = write_resolve_export(p)
    assert res.sound_missing == []
    folder = p.export_dir / "resolve"
    assert (folder / "sound" / "a01.wav").is_file() and (folder / "sound" / "e01.wav").is_file()
    assert not (folder / "sound" / ".work").exists()
    root = ET.parse(folder / "timeline.fcpxml").getroot()
    lanes = sorted(m.get("lane") for m in root.iter("asset-clip") if m.get("audioRole") == "effects")
    assert lanes == ["-3", "-4"]


def test_sound_enabled_without_a_plan_reports_it(fake_story):  # noqa: F811
    res = write_resolve_export(fake_story(music={"enabled": False}))
    assert res.sound_missing == ["sound.yaml"] and not (res.folder / "sound").exists()


def test_a_sound_clip_past_the_end_is_cut_at_the_sequence_end(fake_story, tmp_path):  # noqa: F811
    p = fake_story()
    tl = build_timeline(p)
    clips = export_clips(p, tl, tmp_path / "clips")
    eff = FakeSoundBackend(tail_s=0).generate(SoundJob("e01", 2.0, 1, tmp_path / "e01.wav"))
    sound = [SoundClip("effect", "e01", tl.total - 0.5, eff)]
    root = ET.fromstring(build_timeline_xml(p, tl, clips, [], None, sound).split("\n", 2)[2])
    fx = next(m for m in root.iter("asset-clip") if m.get("lane") == "-4")
    parent = next(c for c in root.find(".//spine").findall("asset-clip") if fx in list(c))
    at = frames(parent.get("offset")) + frames(fx.get("offset")) - frames(parent.get("start"))
    assert at + frames(fx.get("duration")) <= frames(root.find(".//sequence").get("duration"))


def test_export_fades_an_effect_that_runs_past_the_end(fake_story, tmp_path):  # noqa: F811
    from storykit.export.clips import export_sound
    from storykit.music.prep import duration_of
    p = fake_story(music={"enabled": False})
    last = [b.id for b in p.storyboard().beats if b.kind == "image"][-1]
    plan = sp.SoundPlan(effects=[sp.EffectCue(id="e01", beat=last, at=100, seconds=1, prompt="knock")])
    sp.write_plan_if_absent(p, plan)
    st.run_sound(p, FakeSoundBackend(), Words(""))
    st.approve_sound(p, "e01", st.rank(st.candidates(p, plan.effects[0]))[0].take_id)
    tl = build_timeline(p)
    assert sp.effect_time(tl, plan.effects[0]) + 0.5 > tl.total or tl.beats[-1].beat.id != last
    clips, missing = export_sound(p, tl, tmp_path / "sound")
    assert missing == [] and clips
    assert clips[0].start + duration_of(clips[0].path) <= tl.total + 0.03
