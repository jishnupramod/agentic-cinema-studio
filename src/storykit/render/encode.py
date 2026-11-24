from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import tempfile
import threading
import time
import wave
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from PIL import Image, ImageDraw

from filmkit.audio.master import (LIMITER_DBFS, LIMITER_PASSES, LOUDNORM_I, LOUDNORM_SLACK, LOUDNORM_TARGET,  # noqa: F401
                                  LOUDNORM_TP, RATE, _ffmpeg, _ffmpeg_stderr, _write_wav, limiter_pass, loudnorm,
                                  measure_loudness, parse_loudnorm_json, place_audio)
from filmkit.media import ENCODE_STALL_S, MediaError, aac_args, stalled_message
from filmkit.project import atomic_write_text

from ..models import Story
from ..project import StoryProject
from ..timeline import PlacedBeat, Timeline, build_timeline
from .captions import Cue, draw_caption, timeline_cues, to_srt
from .cards import (CardInfo, build_chapter, dim_and_vignette, build_term, build_title, card_info, compose,
                    draw_overlay)
from .motion import SCALE, Box, base_box, box_at, crossfade_alpha, frame_image, move_boxes, progress
from .text import load_font

FADE_S = 0.4
MAX_ZOOM = 1.12


class FramePipe:
    """Streams frames into ffmpeg. A watchdog stops an ffmpeg that takes no frame, or doesn't finish, for
    stall_s seconds (SIGKILL: a stuck encoder ignores SIGTERM), so a render fails plainly instead of hanging."""

    def __init__(self, out: Path, size: tuple[int, int], fps: int, audio: Path | None,
                 crf: int = 18, stall_s: float = ENCODE_STALL_S) -> None:
        self.out = Path(out)
        self.stall_s = stall_s
        self.tmp = self.out.with_name(self.out.name + ".tmp.mp4")
        self.size = size
        self.out.parent.mkdir(parents=True, exist_ok=True)
        head = ["ffmpeg", "-nostdin", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
                "-s", f"{size[0]}x{size[1]}", "-r", str(fps), "-i", "-"]
        video = ["-c:v", "libx264", "-preset", "medium", "-crf", str(crf), "-pix_fmt", "yuv420p"]
        if audio is None:  # silent clip: no second input, no audio stream
            self._cmd = [*head, "-map", "0:v", *video, "-an", "-movflags", "+faststart", str(self.tmp)]
        else:
            self._cmd = [*head, "-i", str(audio), "-map", "0:v", "-map", "1:a", *video, *aac_args(),
                         "-movflags", "+faststart", str(self.tmp)]

    def __enter__(self) -> "FramePipe":
        self._err = tempfile.TemporaryFile()
        try:
            self._proc = subprocess.Popen(self._cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                          stderr=self._err)
        except FileNotFoundError as e:
            self._err.close()
            raise MediaError("ffmpeg not found on PATH") from e
        self._busy_since: float | None = None
        self._stalled = False
        self._done = threading.Event()
        threading.Thread(target=self._watch, name="ffmpeg-watchdog", daemon=True).start()
        return self

    def _watch(self) -> None:
        while not self._done.wait(min(1.0, self.stall_s / 4)):
            since = self._busy_since
            if since is not None and time.monotonic() - since > self.stall_s:
                self._stalled = True
                self._proc.kill()
                return

    def _busy(self, fn):
        self._busy_since = time.monotonic()
        try:
            return fn()
        finally:
            self._busy_since = None

    def _stderr_tail(self) -> str:
        self._err.seek(0)
        return self._err.read().decode("utf-8", "replace").strip()[-500:]

    def write(self, frame: Image.Image) -> None:
        if frame.size != self.size:
            raise ValueError(f"frame is {frame.size}, pipe expects {self.size}")
        data = frame.convert("RGB").tobytes()
        try:
            self._busy(lambda: self._proc.stdin.write(data))
        except OSError:
            self._proc.wait()
            if self._stalled:
                raise MediaError(stalled_message(self.stall_s)) from None
            raise MediaError(f"ffmpeg stopped early: {self._stderr_tail()}") from None

    def _discard(self) -> None:
        if self._proc.poll() is None:
            self._proc.kill()
        self._proc.wait()
        self.tmp.unlink(missing_ok=True)

    def __exit__(self, exc_type, exc, tb) -> bool:
        try:
            if exc_type is not None:
                try:
                    self._busy(self._proc.stdin.close)
                except OSError:
                    pass
                self._discard()
                return False
            try:
                self._busy(self._proc.stdin.close)          # flushes what's buffered: can block too
            except OSError:
                pass
            code = self._busy(self._proc.wait)
            if self._stalled:
                self.tmp.unlink(missing_ok=True)
                raise MediaError(stalled_message(self.stall_s))
            if code != 0:
                self.tmp.unlink(missing_ok=True)
                raise MediaError(f"ffmpeg failed: {self._stderr_tail()}")
            os.replace(self.tmp, self.out)
            return False
        finally:
            self._done.set()
            self._err.close()


@dataclass
class RenderResult:
    video: Path
    srt: Path | None
    duration: float
    frames: int
    seconds: float
    music_missing: list[str] = field(default_factory=list)
    sound_missing: list[str] = field(default_factory=list)
    sound_note: str | None = None


def _load_source(path: Path, out_w: int, out_h: int) -> Image.Image:
    src = Image.open(path).convert("RGB")
    s = out_w * MAX_ZOOM / base_box(src.width, src.height, out_w, out_h).w
    if s < 1:  # avoid aliasing when the output is much smaller than the picture (preview)
        src = src.resize((max(1, round(src.width * s)), max(1, round(src.height * s))), Image.Resampling.LANCZOS)
    return src


def _placeholder(size: tuple[int, int], pb: PlacedBeat, story: Story) -> Image.Image:
    img = Image.new("RGB", size, (128, 128, 128))
    draw = ImageDraw.Draw(img)
    px = max(12, min(size) // 18)
    font = load_font("sans", px, 500, story.cards)
    y = size[1] // 3
    for line in [pb.beat.id, *pb.beat.picture.split("\n")]:
        draw.text((px, y), line[:60], font=font, fill=(30, 30, 30))
        y += round(px * 1.4)
    return img


class _Visuals:
    """Per-beat still material: image sources and cards, loaded lazily and kept only for live beats."""

    def __init__(self, story: Story, beats: list[PlacedBeat], size: tuple[int, int]) -> None:
        self.story, self.beats, self.size = story, beats, size
        self.cache: dict[int, object] = {}
        self.info = card_info([(pb.beat, pb.image) for pb in beats])

    def keep(self, live: set[int]) -> None:
        for k in [k for k in self.cache if k not in live]:
            del self.cache[k]

    def _material(self, i: int):
        if i in self.cache:
            return self.cache[i]
        pb, w, h = self.beats[i], *self.size
        beat, theme = pb.beat, self.story.cards
        if beat.kind == "image":
            mat = _load_source(pb.image, w, h) if pb.image else _placeholder(self.size, pb, self.story)
            if pb.image:
                mat = (mat, *move_boxes(beat.move, mat.width, mat.height, w, h))
        else:
            c, info = beat.card, self.info.get(i, CardInfo(None, None))
            src = None
            if info.picture is not None:
                try:
                    src = _load_source(info.picture, w, h)
                except OSError:
                    src = None
            if c.type == "title":
                layers = build_title(self.size, theme, c.title, c.subtitle, on_picture=src is not None)
            elif c.type == "chapter":
                layers = build_chapter(self.size, theme, c.title, info.number, on_picture=src is not None)
            else:
                layers = build_term(self.size, theme, c.heading, c.body)
            moves = self._card_moves(i, info.picture, src) if src is not None else None
            mat = ("card", layers, src, moves)
        self.cache[i] = mat
        return mat

    def _card_moves(self, i: int, picture: Path, src: Image.Image) -> tuple[Box, Box]:
        """push_in, unless the next beat shows the same picture: then a gentle pull-out that ends on that beat's
        opening framing (starting zoomed in on it by the push-in amount), so the crossfade reveals one framing."""
        w, h = self.size
        nxt = self.beats[i + 1] if i + 1 < len(self.beats) else None
        if nxt is None or nxt.beat.kind != "image" or nxt.image != picture:
            return move_boxes("push_in", src.width, src.height, w, h)
        end = move_boxes(nxt.beat.move, src.width, src.height, w, h)[0]
        k = SCALE["push_in"][1] / SCALE["push_in"][0]  # 1.12; a smaller box at the same centre stays inside the source
        return Box(end.cx, end.cy, end.w / k, end.h / k), end

    def frame(self, i: int, t: float) -> Image.Image:
        pb, w, h = self.beats[i], *self.size
        mat = self._material(i)
        if pb.beat.kind != "image":
            _, layers, src, moves = mat
            if src is None:
                base = Image.new("RGB", (w, h), self.story.cards.paper)
            else:
                u = progress(t, pb.start, pb.end, self.story.timing.crossfade_s)
                base = dim_and_vignette(frame_image(src, box_at(*moves, u), w, h))
            return compose(base, layers, t - pb.start)
        if isinstance(mat, Image.Image):
            return mat.copy()
        src, a, b = mat
        u = progress(t, pb.start, pb.end, self.story.timing.crossfade_s)
        img = frame_image(src, box_at(a, b, u), w, h)
        if pb.beat.overlay:
            ov = min(self.story.timing.overlay_s, pb.duration)
            local = t - pb.start
            fade = min(FADE_S, ov / 2)
            alpha = min(1.0, local / fade, (ov - local) / fade)
            if alpha > 0:
                draw_overlay(img, self.story.cards, pb.beat.overlay, alpha)
        return img


def _active_cue(cues: list[Cue], t: float) -> Cue | None:
    return next((c for c in cues if c.start <= t < c.end), None)


def render_story(project: StoryProject, *, preview: bool = False,
                 progress: Callable[[int, int], None] | None = None) -> RenderResult:
    began = time.perf_counter()
    story = project.story
    timeline = build_timeline(project, allow_missing=preview)
    w, h = story.output_size()
    fps = 30
    if preview:
        w, h, fps = w // 2, h // 2, 15
    size = (w, h)
    mode, cf = story.captions_mode(), story.timing.crossfade_s
    beats = timeline.beats
    cues = timeline_cues(timeline, story.aspect)  # burned: image beats only

    export = project.export_dir
    work = export / ".work"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True, exist_ok=True)
    clips = [(ln.start, ln.file) for pb in beats for ln in pb.lines if ln.file is not None]
    raw, audio = work / "voice.wav", work / "mix.wav"
    place_audio(clips, timeline.total, raw, work)
    music_missing: list[str] = []
    sound_missing: list[str] = []
    sound_note: str | None = None
    layers: list[tuple[Path, Path]] = []
    if story.music.enabled:
        from ..music import mix  # music imports this module
        from ..music.plan import cue_spans, load_plan
        spans = cue_spans(timeline)
        music_missing = [s.id for s in spans]
        if load_plan(project) is not None:
            track, env = work / "music.wav", work / "envelope.wav"
            music_missing = mix.build_music_track(project, timeline, spans, track, work / "music")
            if len(music_missing) < len(spans):
                mix.write_envelope(env, mix.duck_windows(timeline), timeline.total, story.music.duck_db)
                layers.append((track, env))
    if story.sound.enabled:
        from ..music import mix
        from ..sound.mix import build_sound_tracks
        amb, eff, senv = work / "ambience.wav", work / "effects.wav", work / "sound_envelope.wav"
        sound_missing, sound_note = build_sound_tracks(project, timeline, amb, eff, work / "sound")
        if sound_note is not None and sound_note.startswith("no sound.yaml"):
            from filmkit import hf      # never planned because Stable Audio isn't ready: say so, not "run sound"
            reason = hf.sound_ready(story.sound.runtime)
            if reason:
                sound_note = hf.skipped_line(reason)
        if sound_note is None:
            mix.write_envelope(senv, mix.duck_windows(timeline), timeline.total, story.sound.duck_db)
            layers += [(amb, senv), (eff, senv)]
    voice_in = raw
    if layers:
        from ..music import mix
        voice_in = work / "voice_mix.wav"
        mix.mix_layers(raw, layers, voice_in)
    loudnorm(voice_in, audio, timeline.total)

    out = export / ("preview.mp4" if preview else "story.mp4")
    frames = max(1, math.ceil(timeline.total * fps - 1e-9))
    vis = _Visuals(story, beats, size)
    starts = [pb.start for pb in beats]
    with FramePipe(out, size, fps, audio) as pipe:
        for n in range(frames):
            t = n / fps
            i = max(k for k, s in enumerate(starts) if s <= t or k == 0)
            live, frame = {i}, None
            if cf > 0:
                if i + 1 < len(beats) and t >= starts[i + 1] - cf / 2:
                    live.add(i + 1)
                    a = crossfade_alpha(t, starts[i + 1], cf)
                    vis.keep(live)
                    frame = Image.blend(vis.frame(i, t), vis.frame(i + 1, t), a)
                elif i > 0 and t < starts[i] + cf / 2:
                    live.add(i - 1)
                    a = crossfade_alpha(t, starts[i], cf)
                    vis.keep(live)
                    frame = Image.blend(vis.frame(i - 1, t), vis.frame(i, t), a)
            if frame is None:
                vis.keep(live)
                frame = vis.frame(i, t)
            if mode in ("burn", "both"):
                cue = _active_cue(cues, t)
                if cue is not None:
                    draw_caption(frame, cue.text, story.cards, story.aspect)
            pipe.write(frame)
            if progress:
                progress(n + 1, frames)
    srt = None
    if mode in ("srt", "both") and not preview:
        srt = export / "captions.srt"
        atomic_write_text(srt, to_srt(timeline_cues(timeline, story.aspect, include_cards=True)))
    shutil.rmtree(work, ignore_errors=True)
    return RenderResult(video=out, srt=srt, duration=timeline.total, frames=frames,
                        seconds=time.perf_counter() - began, music_missing=music_missing,
                        sound_missing=sound_missing, sound_note=sound_note)


def render_beat_clip(project: StoryProject, timeline: Timeline, index: int, out: Path, *, handle_s: float,
                     fps: int = 30) -> tuple[float, float]:
    """Beat `index` alone (no crossfade blend, no burned captions) plus up to handle_s of its neighbours' time
    each side, clipped to the story. Silent H.264 CRF 16. Returns (head handle, clip length) in seconds,
    both whole frames."""
    story, pb = project.story, timeline.beats[index]
    size = story.output_size()
    first, last = round(pb.start * fps), round(pb.end * fps)
    handle = math.ceil(handle_s * fps - 1e-9)
    f0, f1 = max(0, first - handle), min(round(timeline.total * fps), last + handle)
    vis = _Visuals(story, timeline.beats, size)
    with FramePipe(out, size, fps, None, crf=16) as pipe:
        for f in range(f0, max(f1, f0 + 1)):
            pipe.write(vis.frame(index, f / fps))
    return (first - f0) / fps, (max(f1, f0 + 1) - f0) / fps
