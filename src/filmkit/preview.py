"""`acs film preview`: export/preview.mp4 — the approved clips in shot order (black with the shot id where a shot has
none), the approved dialogue levelled to DIALOGUE_LUFS at each shot's start, and the ambience and effects ducked
under it. A fixed gain and the oversampled limiter finish it; there is no loudness normalisation, so a film with no
dialogue is not pushed up to full level. Never needs ComfyUI, VoiceStudio or the Stable Audio runtime."""
from __future__ import annotations

import os
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from .audio.master import RATE, _ffmpeg, limiter_pass, place_audio
from .audio.mix import HEADROOM_DB, merge_windows, mix_layers, place, write_envelope
from .audio.prep import duration_of, level_effect
from .audio.takes import dialogue_dir, read_dialogue_take
from .media import ENCODE_STALL_S, MediaError, aac_args
from .project import Project, ProjectError
from .sound.mix import layout_sound, load_for_mix
from .timeline import FilmTimeline, ShotSpan, build_film_timeline

DIALOGUE_LUFS = -22.0
PREVIEW_GAIN_DB = 6.0
CRF = 20


@dataclass
class PreviewResult:
    video: Path
    duration: float
    seconds: float
    lines: int
    sound_left_out: list[str] = field(default_factory=list)
    sound_notes: list[str] = field(default_factory=list)


def dialogue_clips(project: Project, timeline: FilmTimeline) -> list[tuple[float, Path]]:
    """(start, wav) for each shot's approved, usable dialogue take, at the shot's start. A shot whose line was
    removed plays no dialogue, whatever `approved.dialogue` says."""
    out = []
    for span in timeline.spans:
        take_id = span.shot.approved.dialogue
        if not take_id or not span.shot.dialogue:
            continue
        try:
            rec = read_dialogue_take(project.root, span.shot.id, take_id)
        except (ProjectError, ValueError):
            continue
        wav = dialogue_dir(project.root, span.shot.id) / (rec.file or "")
        if rec.outcome == "ok" and rec.file and wav.is_file():
            out.append((span.start, wav))
    return out


def _card(span: ShotSpan, size: tuple[int, int], path: Path) -> Path:
    img = Image.new("RGB", size, (0, 0, 0))
    draw = ImageDraw.Draw(img)
    font = ImageFont.load_default(size=max(10, size[1] // 24))
    draw.text((size[0] // 40 + 4, size[1] - size[1] // 12 - 4), f"MISSING {span.shot.id}", fill=(110, 110, 110),
              font=font)
    img.save(path)
    return path


def _segment(span: ShotSpan, size: tuple[int, int], fps: int, work: Path, n: int) -> Path:
    w, h = size
    out = work / f"seg{n:04d}.mp4"
    length = f"{span.length:.6f}"
    enc = ["-r", str(fps), "-t", length, "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", str(CRF),
           "-pix_fmt", "yuv420p", str(out)]
    if span.video is not None:
        vf = (f"scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1,"
              f"fps={fps},tpad=stop_mode=clone:stop_duration={span.length:.3f}")
        _ffmpeg(["-i", str(span.video), "-vf", vf, *enc])
    else:
        card = _card(span, size, work / f"card{n:04d}.png")
        _ffmpeg(["-loop", "1", "-i", str(card), "-vf", f"fps={fps},format=yuv420p", *enc])
    return out


def render_preview(project: Project) -> PreviewResult:
    began = time.perf_counter()
    film = project.film
    timeline = build_film_timeline(project)
    total = timeline.total
    size, fps = (film.width, film.height), film.fps
    export = project.root / "export"
    work = export / ".preview-work"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    try:
        # dialogue, levelled
        lines, spans = [], []
        for k, (start, wav) in enumerate(dialogue_clips(project, timeline)):
            levelled = work / f"line{k:03d}.wav"
            try:
                level_effect(wav, levelled, lufs=DIALOGUE_LUFS)
            except MediaError:
                levelled = wav
            lines.append((start, levelled))
            spans.append((start, start + duration_of(levelled)))
        voice = work / "voice.wav"
        place_audio(lines, total, voice, work / "lines")
        # sound
        layers: list[tuple[Path, Path]] = []
        left_out: list[str] = []
        notes: list[str] = []
        if not film.sound.enabled:
            notes.append("sound is off in film.yaml")
        else:
            plan, note = load_for_mix(project)
            if note:
                notes.append(note)
            else:
                lay = layout_sound(project, timeline, plan, work / "sound")
                left_out, notes = lay.left_out, list(lay.notes)
                amb, eff, env = work / "ambience.wav", work / "effects.wav", work / "envelope.wav"
                place(lay.ambience, total, amb)
                place(lay.effects, total, eff)
                write_envelope(env, merge_windows(spans, total), total, film.sound.duck_db)
                layers = [(amb, env), (eff, env)]
        mixed, master = work / "mix.wav", work / "master.wav"
        mix_layers(voice, layers, mixed)                                 # always HEADROOM_DB down
        limiter_pass(mixed, PREVIEW_GAIN_DB + HEADROOM_DB, master)
        # picture
        segs = [_segment(s, size, fps, work, n) for n, s in enumerate(timeline.spans)]
        listing = work / "segments.txt"
        listing.write_text("".join("file '{}'\n".format(str(s).replace("'", "'\\''")) for s in segs))
        out = export / "preview.mp4"
        tmp = export / "preview.tmp.mp4"
        try:
            _ffmpeg(["-f", "concat", "-safe", "0", "-i", str(listing), "-i", str(master), "-map", "0:v",
                     "-map", "1:a", "-c:v", "copy", *aac_args(), "-ar", str(RATE), "-t", f"{total:.6f}",
                     "-movflags", "+faststart", str(tmp)], timeout=ENCODE_STALL_S + total)
        except MediaError:
            tmp.unlink(missing_ok=True)
            raise
        os.replace(tmp, out)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return PreviewResult(out, total, time.perf_counter() - began, len(lines), left_out, notes)
