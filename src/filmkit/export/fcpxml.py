from __future__ import annotations

import math
import xml.etree.ElementTree as ET
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from ..media import probe_audio, probe_audio_rate
from ..project import Project, ProjectError, atomic_write_text
from ..timeline import build_film_timeline

if TYPE_CHECKING:
    from .sound import SoundClip, SoundExport

HEADER = '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE fcpxml>\n'


def _attach(item: ET.Element, el: ET.Element) -> None:
    """Connected clips go before markers (FCPXML 1.9 element order)."""
    tags = [c.tag for c in item]
    item.insert(tags.index("marker") if "marker" in tags else len(tags), el)


def build_fcpxml(project: Project, sound: Sequence[SoundClip] = ()) -> str:
    # Lazy import: filmkit.audio.* may import filmkit.project at module level, so engine
    # modules like this one must only reach for it inside a function (circular-import rule).
    from ..audio import takes as dialogue_takes

    film = project.film
    fps = film.fps
    t = lambda frames: f"{frames}/{fps}s"
    ts = lambda frames: f"{frames}/{fps}s" if frames else "0s"

    root = ET.Element("fcpxml", version="1.9")
    resources = ET.SubElement(root, "resources")
    ET.SubElement(resources, "format", id="r1", name=f"FFVideoFormat{film.height}p{fps}",
                  frameDuration=f"1/{fps}s", width=str(film.width), height=str(film.height))
    library = ET.SubElement(root, "library")
    event = ET.SubElement(library, "event", name=film.title)
    proj = ET.SubElement(event, "project", name=film.title)
    sequence = ET.SubElement(proj, "sequence", format="r1", duration="0s", tcStart="0s", tcFormat="NDF")
    spine = ET.SubElement(sequence, "spine")

    timeline = build_film_timeline(project)
    seen_scenes = set()
    items: list[tuple[ET.Element, int]] = []
    for n, span in enumerate(timeline.spans, start=1):
        shot, length, offset, video = span.shot, span.length_f, span.start_f, span.video
        if video is not None:
            asset = ET.SubElement(resources, "asset", id=f"a{n}", name=shot.id, start="0s",
                                  duration=t(length), hasVideo="1", format="r1")
            ET.SubElement(asset, "media-rep", kind="original-media", src=video.resolve().as_uri())
            item = ET.SubElement(spine, "asset-clip", ref=f"a{n}", name=shot.id,
                                 offset=t(offset), start="0s", duration=t(length))
        else:
            item = ET.SubElement(spine, "gap", name=f"MISSING {shot.id}",
                                 offset=t(offset), start="0s", duration=t(length))
        items.append((item, offset))
        if shot.dialogue:
            # note must come before marker in FCPXML 1.9's element ordering.
            note = ET.SubElement(item, "note")
            note.text = shot.dialogue
        if shot.approved.dialogue and shot.dialogue:   # a removed line exports no dialogue
            try:
                rec = dialogue_takes.read_dialogue_take(project.root, shot.id, shot.approved.dialogue)
            except ProjectError:
                rec = None
            wav = None
            if rec is not None and rec.outcome == "ok" and rec.file:
                candidate = dialogue_takes.dialogue_dir(project.root, shot.id) / rec.file
                if candidate.exists():
                    wav = candidate
            if wav is not None:
                # Measure the WAV itself — never trust the sidecar's `duration` field.
                d_frames = math.ceil(probe_audio(wav) * fps)
                d_asset = ET.SubElement(resources, "asset", id=f"d{n}",
                                        name=f"{shot.approved.dialogue} {shot.id}", start="0s",
                                        duration=t(d_frames), hasAudio="1", audioSources="1",
                                        audioChannels="1", audioRate=str(probe_audio_rate(wav)))
                ET.SubElement(d_asset, "media-rep", kind="original-media", src=wav.resolve().as_uri())
                ET.SubElement(item, "asset-clip", ref=f"d{n}", lane="-1", offset=item.get("start"),
                             start="0s", duration=t(d_frames), audioRole="dialogue")
        if shot.scene not in seen_scenes:
            seen_scenes.add(shot.scene)
            ET.SubElement(item, "marker", start="0s", duration=t(1), value=f"Scene {shot.scene}")
    total_f = timeline.total_f
    for clip in sound:
        clip_f = round(clip.start * fps)
        k = max((i for i, (_, s) in enumerate(items) if s <= clip_f), default=0)
        item, item_f = items[k]
        frames = math.ceil(probe_audio(clip.path) * fps - 1e-6)  # float noise must not add a frame
        shown = max(1, min(frames, total_f - clip_f))
        aid, name = f"x_{clip.cue}", f"{clip.kind} {clip.cue}"
        asset = ET.SubElement(resources, "asset", id=aid, name=name, start="0s", duration=t(frames), hasAudio="1",
                              audioSources="1", audioChannels="2", audioRate=str(probe_audio_rate(clip.path)))
        ET.SubElement(asset, "media-rep", kind="original-media", src=clip.path.resolve().as_uri())
        el = ET.Element("asset-clip", ref=aid, name=name, lane="-2" if clip.kind == "ambience" else "-3",
                        offset=ts(clip_f - item_f), start="0s", duration=t(shown), audioRole="effects")
        _attach(item, el)
    sequence.set("duration", t(total_f))
    return HEADER + ET.tostring(root, encoding="unicode") + "\n"


def write_timeline(project: Project) -> Path:
    out = project.root / "export/timeline.fcpxml"
    atomic_write_text(out, build_fcpxml(project))
    return out


@dataclass
class TimelineExport:
    path: Path
    sound: "SoundExport | None"


def write_timeline_with_sound(project: Project) -> TimelineExport:
    from .sound import export_sound  # lazy (circular-import rule)

    sound = export_sound(project, build_film_timeline(project)) if project.film.sound.enabled else None
    out = project.root / "export/timeline.fcpxml"
    atomic_write_text(out, build_fcpxml(project, sound.clips if sound else ()))
    return TimelineExport(out, sound)
