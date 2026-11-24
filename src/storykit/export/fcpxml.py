"""The Resolve export: per-beat clips, trimmed music and an FCPXML 1.9 timeline (voice lane -1, music lane -2, ambience lane -3, effects lane -4)."""
from __future__ import annotations

import math
import shutil
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Sequence

from filmkit.media import probe_audio, probe_audio_rate
from filmkit.project import atomic_write_text

from ..music.plan import CueSpan, cue_spans, load_plan
from ..project import StoryProject
from ..render.captions import timeline_cues, to_srt
from ..timeline import Timeline, build_timeline
from .clips import FPS, SoundClip, export_clips, export_music, export_sound

HEADER = '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE fcpxml>\n'


def _t(frames: int) -> str:
    return f"{frames}/{FPS}s" if frames else "0s"


def _f(seconds: float) -> int:
    return round(seconds * FPS)


def build_timeline_xml(project: StoryProject, timeline: Timeline, clips: list[tuple[Path, float, float]],
                       music: list[tuple[CueSpan, Path]], srt: Path | None,
                       sound: Sequence[SoundClip] = ()) -> str:
    """FCPXML 1.9 for the story. `clips` are (file, head handle s, length s) per beat; `music` the trimmed cue
    files; `sound` the ambience and effect files (lanes -3, -4). `srt` is not representable in FCPXML; it stays beside the timeline for Resolve's subtitle import."""
    story = project.story
    w, h = story.output_size()
    root = ET.Element("fcpxml", version="1.9")
    res = ET.SubElement(root, "resources")
    fmt = ET.SubElement(res, "format", id="r1", frameDuration=f"1/{FPS}s", width=str(w), height=str(h))
    if (w, h) == (1920, 1080):
        fmt.set("name", f"FFVideoFormat1080p{FPS}")
    event = ET.SubElement(ET.SubElement(root, "library"), "event", name=story.title)
    proj = ET.SubElement(event, "project", name=story.title)
    seq = ET.SubElement(proj, "sequence", format="r1", duration=_t(_f(timeline.total)), tcStart="0s", tcFormat="NDF")
    spine = ET.SubElement(seq, "spine")

    cf = _f(story.timing.crossfade_s)
    items: list[ET.Element] = []
    bounds: list[tuple[int, int, int]] = []  # per beat: start, end, head frames
    for n, (pb, (path, head, length)) in enumerate(zip(timeline.beats, clips), start=1):
        s, e, hf, lf = _f(pb.start), _f(pb.end), _f(head), _f(length)
        bounds.append((s, e, hf))
        asset = ET.SubElement(res, "asset", id=f"a{n}", name=pb.beat.id, start="0s", duration=_t(lf),
                              hasVideo="1", format="r1")
        ET.SubElement(asset, "media-rep", kind="original-media", src=Path(path).resolve().as_uri())
        if n > 1 and cf > 0:
            ps, pe, _ = bounds[n - 2]
            prev_tail = _f(clips[n - 2][2]) - _f(clips[n - 2][1]) - (pe - ps)
            if hf >= cf - cf // 2 and prev_tail >= cf // 2:
                ET.SubElement(spine, "transition", name="Cross Dissolve", offset=_t(s - cf // 2), duration=_t(cf))
        item = ET.SubElement(spine, "asset-clip", ref=f"a{n}", name=pb.beat.id, offset=_t(s), start=_t(hf),
                             duration=_t(e - s))
        items.append(item)
        if pb.lines:  # note first, then connected clips, then markers (FCPXML 1.9 element order)
            ET.SubElement(item, "note").text = " ".join(ln.text for ln in pb.lines)

    for n, (pb, item) in enumerate(zip(timeline.beats, items), start=1):
        s, _, hf = bounds[n - 1]
        for ln in pb.lines:
            if ln.file is None:
                continue
            frames = math.ceil(probe_audio(ln.file) * FPS)
            aid = f"l{n}_{ln.n}"
            a = ET.SubElement(res, "asset", id=aid, name=f"{pb.beat.id} line {ln.n}", start="0s",
                              duration=_t(frames), hasAudio="1", audioSources="1", audioChannels="1",
                              audioRate=str(probe_audio_rate(ln.file)))
            ET.SubElement(a, "media-rep", kind="original-media", src=Path(ln.file).resolve().as_uri())
            ET.SubElement(item, "asset-clip", ref=aid, name=f"{pb.beat.id} line {ln.n}", lane="-1",
                          offset=_t(hf + _f(ln.start) - s), start="0s", duration=_t(frames), audioRole="dialogue")

    for span, path in music:
        k = max((i for i, (s, _, _) in enumerate(bounds) if s <= _f(span.start)), default=0)
        s, _, hf = bounds[k]
        frames = math.ceil(probe_audio(path) * FPS)
        aid = f"m_{span.id}"
        a = ET.SubElement(res, "asset", id=aid, name=f"music {span.id}", start="0s", duration=_t(frames),
                          hasAudio="1", audioSources="1", audioChannels="2",
                          audioRate=str(probe_audio_rate(path)))
        ET.SubElement(a, "media-rep", kind="original-media", src=Path(path).resolve().as_uri())
        ET.SubElement(items[k], "asset-clip", ref=aid, name=f"music {span.id}", lane="-2",
                      offset=_t(hf + _f(span.start) - s), start="0s",
                      duration=_t(min(frames, _f(span.end) - _f(span.start))), audioRole="music")

    for clip in sound:
        k = max((i for i, (s, _, _) in enumerate(bounds) if s <= _f(clip.start)), default=0)
        s, _, hf = bounds[k]
        frames = math.ceil(probe_audio(clip.path) * FPS)
        shown = max(1, min(frames, _f(timeline.total) - _f(clip.start)))
        aid, name = f"x_{clip.cue}", f"{clip.kind} {clip.cue}"
        a = ET.SubElement(res, "asset", id=aid, name=name, start="0s", duration=_t(frames),
                          hasAudio="1", audioSources="1", audioChannels="2",
                          audioRate=str(probe_audio_rate(clip.path)))
        ET.SubElement(a, "media-rep", kind="original-media", src=Path(clip.path).resolve().as_uri())
        ET.SubElement(items[k], "asset-clip", ref=aid, name=name, lane="-3" if clip.kind == "ambience" else "-4",
                      offset=_t(hf + _f(clip.start) - s), start="0s", duration=_t(shown), audioRole="effects")

    for pb, item, (_, _, hf) in zip(timeline.beats, items, bounds):
        card = pb.beat.card
        if pb.beat.kind == "card" and card is not None and card.type == "chapter":
            ET.SubElement(item, "marker", start=_t(hf), duration=_t(1), value=card.title)
    return HEADER + ET.tostring(root, encoding="unicode") + "\n"


@dataclass
class ResolveExport:
    folder: Path
    music_missing: list[str] = field(default_factory=list)
    sound_missing: list[str] = field(default_factory=list)


def write_resolve_export(project: StoryProject, *,
                         progress: Callable[[int, int], None] | None = None) -> ResolveExport:
    """Build export/resolve (clips/, music/, captions.srt, timeline.fcpxml) in export/.resolve.tmp and swap it
    in; a failure leaves any previous export/resolve untouched. Missing image or voice picks raise StoryError;
    a cue without music is left off the music lane and reported in `music_missing`; sound likewise in `sound_missing`."""
    timeline = build_timeline(project, allow_missing=False)
    export = project.export_dir
    final, tmp, old = export / "resolve", export / ".resolve.tmp", export / ".resolve.old"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    try:
        clips = export_clips(project, timeline, tmp / "clips", progress=progress)
        music: list[tuple[CueSpan, Path]] = []
        missing: list[str] = []
        if project.story.music.enabled:
            spans = cue_spans(timeline)
            if load_plan(project) is None:
                missing = [s.id for s in spans]
            else:
                music, missing = export_music(project, spans, tmp / "music")
        sound: list[SoundClip] = []
        sound_missing: list[str] = []
        if project.story.sound.enabled:
            sound, sound_missing = export_sound(project, timeline, tmp / "sound")
            if not sound:
                shutil.rmtree(tmp / "sound", ignore_errors=True)
        # from this export's own timeline (all narration, card lines too), as render writes it
        srt = tmp / "captions.srt"
        atomic_write_text(srt, to_srt(timeline_cues(timeline, project.story.aspect, include_cards=True)))
        xml = build_timeline_xml(project, timeline, clips, music, srt, sound)
        # the files are probed where they were built but must be referenced where they will live
        xml = xml.replace(tmp.resolve().as_uri() + "/", final.resolve().as_uri() + "/")
        atomic_write_text(tmp / "timeline.fcpxml", xml)
        shutil.rmtree(old, ignore_errors=True)
        had_old = final.exists()
        if had_old:
            final.rename(old)
        try:
            tmp.rename(final)
        except OSError:
            if had_old:
                old.rename(final)
            raise
        shutil.rmtree(old, ignore_errors=True)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    return ResolveExport(final, missing, sound_missing)
