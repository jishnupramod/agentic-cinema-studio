import hashlib
import math
import re
import subprocess
import wave
from pathlib import Path

import pytest
from PIL import Image

from filmkit.media import MediaError, probe_audio, probe_audio_rate, probe_video
from storykit.models import Beat, Card, ImageTake, Line, LineTake, Storyboard
from storykit.project import StoryError
from storykit.render import encode
from storykit.render.encode import FramePipe, RATE, loudnorm, parse_loudnorm_json, place_audio, render_story

from .conftest import png

TIMING = {"lead_s": 0.1, "tail_s": 0.1, "gap_s": 0.1, "min_beat_s": 1.0, "title_s": 1.0, "chapter_s": 1.0,
          "crossfade_s": 0.4, "overlay_s": 1.0}


def write_wav(path: Path, seconds: float, rate: int = 24000, value: int = 1000) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(value.to_bytes(2, "little", signed=True) * int(seconds * rate))
    return path


def read_wav(path: Path):
    with wave.open(str(path), "rb") as w:
        return w.getframerate(), w.getnchannels(), w.readframes(w.getnframes())


def samples(data: bytes):
    return memoryview(data).cast("h")


def test_place_audio(tmp_path):
    a, b = write_wav(tmp_path / "a.wav", 1.0), write_wav(tmp_path / "b.wav", 1.0)
    out = tmp_path / "out.wav"
    place_audio([(0.5, a), (2.0, b)], 4.0, out, tmp_path / "work")
    rate, ch, data = read_wav(out)
    s = samples(data)
    assert rate == RATE and ch == 1 and len(s) == 4 * RATE
    assert s[0] == 0 and s[int(0.4 * RATE)] == 0 and s[int(1.0 * RATE)] != 0
    assert s[int(2.5 * RATE)] != 0 and s[int(3.5 * RATE)] == 0
    assert all(v == 0 for v in s[int(1.6 * RATE):int(1.9 * RATE)])
    assert all(v == 0 for v in s[: int(0.45 * RATE)])


def test_place_audio_cut_at_end(tmp_path):
    a = write_wav(tmp_path / "a.wav", 2.0)
    out = tmp_path / "out.wav"
    place_audio([(1.0, a)], 2.0, out, tmp_path / "work")
    _, _, data = read_wav(out)
    assert len(samples(data)) == 2 * RATE and samples(data)[-1] != 0


def test_loudnorm(tmp_path):
    tone = tmp_path / "tone.wav"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
                    "-ar", "24000", "-ac", "1", str(tone)], check=True)
    out = tmp_path / "n.wav"
    loudnorm(tone, out)
    assert probe_audio_rate(out) == 48000 and probe_audio(out) == pytest.approx(2.0, abs=0.1)


def test_loudnorm_silent_copied(tmp_path):
    src = tmp_path / "s.wav"
    place_audio([], 1.0, src, tmp_path / "work")
    out = tmp_path / "n.wav"
    loudnorm(src, out)
    assert out.read_bytes() == src.read_bytes()


def has_audio(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=codec_name",
                        "-of", "csv=p=0", str(path)], capture_output=True, text=True)
    return r.stdout.strip() == "aac"


def test_frame_pipe(tmp_path):
    audio = tmp_path / "a.wav"
    place_audio([], 10 / 10, audio, tmp_path / "w")
    out = tmp_path / "o.mp4"
    with FramePipe(out, (64, 48), 10, audio) as pipe:
        for i in range(10):
            pipe.write(Image.new("RGB", (64, 48), (i * 20, 0, 0)))
    frames, fps = probe_video(out)
    assert frames == 10 and fps == 10 and has_audio(out)
    assert not list(tmp_path.glob("*.tmp.mp4"))


def test_frame_pipe_error_leaves_nothing(tmp_path):
    audio = tmp_path / "a.wav"
    place_audio([], 1.0, audio, tmp_path / "w")
    out = tmp_path / "o.mp4"
    with pytest.raises(RuntimeError):
        with FramePipe(out, (64, 48), 10, audio) as pipe:
            pipe.write(Image.new("RGB", (64, 48)))
            raise RuntimeError("boom")
    assert not out.exists() and not list(tmp_path.glob("*.tmp.mp4"))


def test_frame_pipe_ffmpeg_dies(tmp_path):
    out = tmp_path / "o.mp4"
    with pytest.raises(MediaError):
        with FramePipe(out, (64, 48), 10, tmp_path / "missing.wav") as pipe:
            for _ in range(200):
                pipe.write(Image.new("RGB", (64, 48)))
    assert not out.exists() and not list(tmp_path.glob("*.tmp.mp4"))


# --- render_story -----------------------------------------------------------------------------------

def image_take(p, bid, color):
    d = p.beat_images_dir(bid)
    png(d / "i001.png", size=(96, 54), color=color)
    p.write_record(d, ImageTake(take_id="i001", beat=bid, file="i001.png", prompt="p", negative="n", seed=1,
                                template="t", width=96, height=54, inputs_hash="h", created="now"), "i001")


def line_take(p, bid, n, seconds):
    d = p.line_dir(bid, n)
    write_wav(d / "t001.wav", seconds)
    p.write_record(d, LineTake(take_id="t001", beat=bid, line=n, file="t001.wav", text_sent="x", seed=1,
                               engine="e", duration=seconds, inputs_hash="h", created="now"), "t001")


@pytest.fixture
def fake_story(make_story):
    def make(aspect="9:16", picks=True, **fields):
        p = make_story(aspect=aspect, timing=TIMING, **fields)
        beats = [
            Beat(id="b001", kind="card", card=Card(type="title", title="The Tale", subtitle="Sub")),
            Beat(id="b002", kind="image", picture="a red barn", overlay="Barn, 1902",
                 lines=[Line(speaker="n", text="A short line for the barn image.", take="t001" if picks else None)],
                 image="i001" if picks else None),
            Beat(id="b003", kind="card", card=Card(type="chapter", title="Part Two")),
            Beat(id="b004", kind="card", card=Card(type="term", heading="Term", body="short body")),
        ]
        p.save_storyboard(Storyboard(script_hash="h", beats=beats))
        if picks:
            image_take(p, "b002", (200, 80, 60))
            line_take(p, "b002", 1, 0.8)
        return p
    return make


def test_render_preview(fake_story):
    p = fake_story(captions="both")
    seen = []
    res = render_story(p, preview=True, progress=lambda d, t: seen.append((d, t)))
    assert res.video == p.export_dir / "preview.mp4" and res.srt is None
    frames, fps = probe_video(res.video)
    assert fps == 15 and abs(frames - round(res.duration * 15)) <= 1 and res.frames == frames
    assert seen[-1] == (res.frames, res.frames)
    assert not (p.export_dir / ".work").exists() and not (p.export_dir / "captions.srt").exists()


def test_render_full_916(fake_story):
    p = fake_story(captions="both")
    res = render_story(p)
    assert res.video == p.export_dir / "story.mp4"
    frames, fps = probe_video(res.video)
    assert fps == 30 and frames == res.frames
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v", "-show_entries", "stream=width,height",
                          "-of", "csv=p=0", str(res.video)], capture_output=True, text=True).stdout.strip()
    assert out == "1080,1920" and has_audio(res.video)
    srt = res.srt.read_text(encoding="utf-8")
    assert res.srt == p.export_dir / "captions.srt" and srt.count("-->") == 1 and "barn image" in srt


def test_render_srt_only_has_no_burn(fake_story, monkeypatch):
    p = fake_story(aspect="16:9", captions="srt")
    called = []
    monkeypatch.setattr(encode, "draw_caption", lambda *a, **k: called.append(1))
    res = render_story(p, preview=True)
    assert not called and res.srt is None
    res = render_story(p)
    assert res.srt.is_file()
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v", "-show_entries", "stream=width,height",
                          "-of", "csv=p=0", str(res.video)], capture_output=True, text=True).stdout.strip()
    assert out == "1920,1080"


def test_frame_matches_direct(fake_story, monkeypatch):
    from storykit.render import motion
    from storykit.timeline import build_timeline
    p = fake_story(captions="srt")
    frames = {}
    real = FramePipe.write

    def spy(self, frame):
        frames[len(frames)] = frame.copy()
        real(self, frame)

    monkeypatch.setattr(FramePipe, "write", spy)
    render_story(p, preview=True)
    tl = build_timeline(p)
    pb = tl.beats[1]
    fps, (w, h) = 15, (540, 960)
    n = int((pb.start + 0.5) * fps)  # inside the beat, clear of crossfades, overlay fully in
    t = n / fps
    src = Image.open(pb.image).convert("RGB")
    s = w * 1.12 / motion.base_box(*src.size, w, h).w
    if s < 1:
        src = src.resize((round(src.width * s), round(src.height * s)), Image.Resampling.LANCZOS)
    a, b = motion.move_boxes(pb.beat.move, src.width, src.height, w, h)
    u = motion.progress(t, pb.start, pb.end, 0.4)
    want = motion.frame_image(src, motion.box_at(a, b, u), w, h)
    from storykit.render.cards import draw_overlay
    draw_overlay(want, p.story.cards, pb.beat.overlay, 1.0)
    assert hashlib.md5(frames[n].tobytes()).hexdigest() == hashlib.md5(want.tobytes()).hexdigest()


def test_missing_picks(fake_story):
    p = fake_story(picks=False)
    with pytest.raises(StoryError, match="b002"):
        render_story(p)
    assert not (p.export_dir / "story.mp4").exists()


def test_preview_missing_picks(fake_story):
    p = fake_story(picks=False)
    res = render_story(p, preview=True)
    assert res.video.is_file()


def test_ffmpeg_never_reads_terminal(tmp_path, monkeypatch):
    calls = []
    real = subprocess.run
    monkeypatch.setattr(encode.subprocess, "run",
                        lambda cmd, **kw: (calls.append((cmd, kw)), real(cmd, **kw))[1])
    a = write_wav(tmp_path / "a.wav", 0.5)
    place_audio([(0.0, a)], 1.0, tmp_path / "o.wav", tmp_path / "w")
    loudnorm(tmp_path / "o.wav", tmp_path / "n.wav")
    assert calls and all("-nostdin" in c and kw["stdin"] is subprocess.DEVNULL for c, kw in calls)
    pipe = FramePipe(tmp_path / "x.mp4", (64, 48), 10, tmp_path / "n.wav")
    assert "-nostdin" in pipe._cmd


def test_loudnorm_exact_length(tmp_path):
    tone = tmp_path / "tone.wav"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=1.995",
                    "-ar", "48000", "-ac", "1", str(tone)], check=True)
    out = tmp_path / "n.wav"
    loudnorm(tone, out, 2.0)
    assert probe_audio(out) == pytest.approx(2.0, abs=0.001)


LOUDNORM_STDERR = """[Parsed_loudnorm_0 @ 0x600001c1c000]
{
\t"input_i" : "-31.52",
\t"input_tp" : "-19.87",
\t"input_lra" : "3.10",
\t"input_thresh" : "-41.80",
\t"output_i" : "-16.05",
\t"output_tp" : "-2.10",
\t"output_lra" : "2.40",
\t"output_thresh" : "-26.35",
\t"normalization_type" : "dynamic",
\t"target_offset" : "2.05"
}
"""


def test_parse_loudnorm_json():
    got = parse_loudnorm_json("size=N/A time=00:00:20.00 speed=300x\n" + LOUDNORM_STDERR)
    assert got == {"input_i": -31.52, "input_tp": -19.87, "input_lra": 3.10, "input_thresh": -41.80,
                   "target_offset": 2.05}


def test_parse_loudnorm_json_unusable():
    assert parse_loudnorm_json("ffmpeg version 9\nno json here") is None
    assert parse_loudnorm_json(LOUDNORM_STDERR.replace('"-31.52"', '"-inf"')) is None
    assert parse_loudnorm_json("{ not json }") is None


def speech_like_wav(path: Path, seconds: float = 20.0, tail_s: float = 2.0) -> Path:
    n, amp = round(seconds * RATE), 10 ** (-30 / 20)
    buf = bytearray()
    for i in range(n):
        t = i / RATE
        if t < seconds - tail_s and (t % 1.0) < 0.6:
            v = sum(math.sin(2 * math.pi * 220 * k * t) / k for k in (1, 2, 3)) / 1.83 * amp
        else:
            v = 0.0
        buf += round(v * 32767).to_bytes(2, "little", signed=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(bytes(buf))
    return path


def measure_ebur128(path: Path) -> tuple[float, float]:
    r = subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-i", str(path), "-af", "ebur128=peak=true",
                        "-f", "null", "-"], capture_output=True, text=True, stdin=subprocess.DEVNULL)
    summary = r.stderr[r.stderr.rindex("Summary:"):]
    i = float(re.search(r"\bI:\s+(-?[\d.]+) LUFS", summary).group(1))
    tp = float(re.search(r"Peak:\s+(-?[\d.]+) dBFS", summary).group(1))
    return i, tp


def test_loudnorm_hits_target(tmp_path):
    src = speech_like_wav(tmp_path / "speech.wav")
    out = tmp_path / "n.wav"
    loudnorm(src, out)
    i, tp = measure_ebur128(out)
    print("measured", i, tp)
    assert i == pytest.approx(-14.0, abs=0.5) and tp <= -1.0
    assert probe_audio(out) == pytest.approx(probe_audio(src), abs=0.001)


SP_DB, CLICK = -20, 0.35
QUIET_DB, QUIET_CLICK = -30, 0.5


def peaky_speech_wav(path: Path, sp_db: float = SP_DB, click: float = CLICK) -> Path:
    """Speech-like bursts with a sharp click every 1.5 s: high crest factor."""
    n, amp = 20 * RATE, 10 ** (sp_db / 20)
    buf = bytearray()
    for i in range(n):
        t = i / RATE
        v = 0.0
        if t < 18 and (t % 1.0) < 0.6:
            v = sum(math.sin(2 * math.pi * 220 * k * t) / k for k in (1, 2, 3)) / 1.83 * amp
        if t < 18 and (t % 1.5) < 0.002:
            v += click * math.sin(2 * math.pi * 3000 * t) * (1 - (t % 1.5) / 0.002)
        buf += round(max(-1, min(1, v)) * 32767).to_bytes(2, "little", signed=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(bytes(buf))
    return path


def test_loudnorm_reaches_target_with_sharp_peaks(tmp_path):
    src = peaky_speech_wav(tmp_path / "peaky.wav")
    m = encode.measure_loudness(src)
    assert m["input_tp"] + (-14 - m["input_i"]) > -1.5  # linear mode is impossible: forces the limiter path
    out = tmp_path / "n.wav"
    loudnorm(src, out)
    i, tp = measure_ebur128(out)
    print("peaky", m, i, tp)
    assert i == pytest.approx(-14.0, abs=0.5) and tp <= -1.0
    assert probe_audio(out) == pytest.approx(probe_audio(src), abs=0.001)
    assert not [p for p in tmp_path.iterdir() if p.is_dir()]


def test_loudnorm_iterates_when_limiter_undershoots(tmp_path):
    src = peaky_speech_wav(tmp_path / "quiet.wav", sp_db=QUIET_DB, click=QUIET_CLICK)
    m = encode.measure_loudness(src)
    gain = -14 - m["input_i"]
    one = encode.limiter_pass(src, gain, tmp_path / "one.wav")
    print("quiet", m, "one pass", one["input_i"])
    assert m["input_tp"] + gain > -1.5 and one["input_i"] < -14.7  # a single limiter pass would stay short
    out = tmp_path / "n.wav"
    loudnorm(src, out)
    i, tp = measure_ebur128(out)
    print("quiet result", i, tp)
    assert i == pytest.approx(-14.0, abs=0.5) and tp <= -1.0
    assert probe_audio(out) == pytest.approx(probe_audio(src), abs=0.001)
    assert not [p for p in tmp_path.iterdir() if p.is_dir()]


def test_limiter_pass_holds_the_true_peak(tmp_path):
    """A 12 kHz sine sampled 45° off its crests: every sample sits 3 dB under the true peak, so a limiter that only
    sees samples lets the true peak through and the final trim has to give back loudness (music under the voice)."""
    src, amp, buf = tmp_path / "sine.wav", 10 ** (-20 / 20), bytearray()
    for i in range(5 * RATE):
        v = amp * math.sin(2 * math.pi * 12000 * i / RATE + math.pi / 4)
        buf += round(v * 32767).to_bytes(2, "little", signed=True)
    with wave.open(str(src), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(bytes(buf))
    got = encode.limiter_pass(src, 20.0, tmp_path / "lim.wav")
    assert got["input_tp"] <= encode.LIMITER_DBFS + 0.3


def test_loudnorm_falls_back_to_single_pass(tmp_path, monkeypatch):
    from filmkit.audio import master
    monkeypatch.setattr(master, "measure_loudness", lambda wav: None)
    tone = tmp_path / "tone.wav"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
                    "-ar", "48000", "-ac", "1", str(tone)], check=True)
    out = tmp_path / "n.wav"
    loudnorm(tone, out, 2.0)
    assert probe_audio(out) == pytest.approx(2.0, abs=0.001)


def test_srt_has_card_narration_but_cards_are_not_burned(fake_story, monkeypatch):
    p = fake_story(captions="both")

    def narrate(b):
        b.lines = [Line(speaker="n", text="Words spoken over the term card.", take="t001")]
    p.update_beat("b004", narrate)
    line_take(p, "b004", 1, 0.8)
    burned = []
    real = encode.draw_caption
    monkeypatch.setattr(encode, "draw_caption", lambda frame, text, *a: (burned.append(text), real(frame, text, *a)))
    written = []
    real_write = encode.atomic_write_text
    monkeypatch.setattr(encode, "atomic_write_text", lambda path, text: (written.append(path), real_write(path, text)))
    res = render_story(p)
    srt = res.srt.read_text(encoding="utf-8")
    assert srt.count("-->") == 2 and "term card" in srt and "barn image" in srt
    assert burned and not any("term card" in t for t in burned)
    assert written == [p.export_dir / "captions.srt"] and not list(p.export_dir.glob("*.tmp"))


def test_music_disabled_does_not_mix(fake_story, monkeypatch):
    from storykit.music import mix
    p = fake_story(music={"enabled": False})
    monkeypatch.setattr(mix, "mix_with_voice", lambda *a: pytest.fail("mix_with_voice called"))
    monkeypatch.setattr(mix, "build_music_track", lambda *a: pytest.fail("build_music_track called"))
    res = render_story(p, preview=True)
    assert res.music_missing == []


def test_music_enabled_without_plan_is_as_before(fake_story, monkeypatch):
    from storykit.music import mix
    p = fake_story()
    monkeypatch.setattr(mix, "mix_with_voice", lambda *a: pytest.fail("mix_with_voice called"))
    res = render_story(p, preview=True)
    assert res.music_missing == ["c01"]


def _frames_by_time(p, monkeypatch, preview=True):
    frames = {}
    real = FramePipe.write

    def spy(self, frame):
        frames[len(frames)] = frame.copy()
        real(self, frame)

    monkeypatch.setattr(FramePipe, "write", spy)
    render_story(p, preview=preview)
    return frames


def test_term_card_animates_then_holds_still(fake_story, monkeypatch):
    from storykit.timeline import build_timeline
    p = fake_story(captions="srt")
    frames = _frames_by_time(p, monkeypatch)
    pb = build_timeline(p).beats[3]  # term card on paper
    fps = 15
    early, settled, later = (frames[int((pb.start + dt) * fps)] for dt in (0.1, 1.0, 1.4))
    assert pb.end - pb.start > 1.6  # clear of the outgoing crossfade
    assert settled.tobytes() == later.tobytes()
    assert early.tobytes() != settled.tobytes()


def test_title_card_uses_the_first_picture_with_vignette(fake_story, monkeypatch):
    from storykit.timeline import build_timeline
    p = fake_story(captions="srt")
    frames = _frames_by_time(p, monkeypatch)
    pb = build_timeline(p).beats[0]
    # well before the end-of-beat crossfade into the next picture
    f = frames[int((pb.start + 0.5) * 15)]
    r, g, b = f.getpixel((f.width // 2, round(f.height * 0.12)))  # above the title block: barn red, vignetted
    assert r > g + 15 and r < 200 * 0.6 * 0.7  # the picture (200, 80, 60) shows through: dimmed to 60 %, then vignetted
    assert f.getpixel((1, 1)) != (0x15, 0x12, 0x0F)  # not flat paper


def test_chapter_without_a_following_picture_is_flat_paper(fake_story, monkeypatch):
    from storykit.timeline import build_timeline
    p = fake_story(captions="srt")
    frames = _frames_by_time(p, monkeypatch)
    pb = build_timeline(p).beats[2]  # chapter b003: no image beat after it
    f = frames[int((pb.start + 1.0) * 15)]
    assert f.getpixel((2, 2)) == (0x15, 0x12, 0x0F)


def test_unreadable_card_picture_falls_back_to_paper(fake_story, monkeypatch):
    from storykit.timeline import build_timeline
    p = fake_story(captions="srt")
    pb = build_timeline(p).beats[1]
    pb.image.write_bytes(b"not a png")
    from storykit.render.encode import _Visuals
    tl = build_timeline(p, allow_missing=True)
    vis = _Visuals(p.story, tl.beats, (540, 960))
    f = vis.frame(0, tl.beats[0].start + 1.0)
    assert f.getpixel((2, 2)) == (0x15, 0x12, 0x0F)


def _textured_take(p, bid, size=(800, 600)):
    """A picture with fine detail everywhere, so two framings of it that differ by a few per cent do not match."""
    import math as m
    im = Image.new("RGB", size)
    im.putdata([(int(127 + 120 * m.sin(x / 7.0)), int(127 + 120 * m.sin(y / 9.0)), int(127 + 120 * m.sin((x + y) / 11.0)))
                for y in range(size[1]) for x in range(size[0])])
    d = p.beat_images_dir(bid)
    d.mkdir(parents=True, exist_ok=True)
    im.save(d / "i001.png")
    p.write_record(d, ImageTake(take_id="i001", beat=bid, file="i001.png", prompt="p", negative="n", seed=1,
                                template="t", width=size[0], height=size[1], inputs_hash="h", created="now"), "i001")


def test_chapter_card_ends_on_the_next_beats_opening_framing(make_story):
    """A chapter card over the next beat's own picture pulls out onto that beat's first framing, so the
    crossfade between them shows one picture (lifting the dim, fading the text), not a double exposure."""
    from storykit.render.cards import dim_and_vignette
    from storykit.render.encode import _Visuals
    from storykit.render.motion import box_at, frame_image, move_boxes
    from storykit.timeline import build_timeline
    p = make_story(aspect="16:9", timing=TIMING)
    beats = [Beat(id="b001", kind="card", card=Card(type="chapter", title="Two")),
             Beat(id="b002", kind="image", picture="a field", move="pan_right", hold=2.0, image="i001")]
    p.save_storyboard(Storyboard(script_hash="h", beats=beats))
    _textured_take(p, "b002")
    tl = build_timeline(p)
    size = (960, 540)
    vis = _Visuals(p.story, tl.beats, size)
    _, layers, src, (start, end) = vis._material(0)
    assert end == move_boxes("pan_right", src.width, src.height, *size)[0]
    assert (start.cx, start.cy) == (end.cx, end.cy)  # a pull-out: starts zoomed in on that framing by 1.12
    assert start.w == pytest.approx(end.w / 1.12) and start.h == pytest.approx(end.h / 1.12)

    def mad(a, b, keep):
        pa, pb_, pk = a.get_flattened_data(), b.get_flattened_data(), keep.get_flattened_data()
        n = sum(1 for k in pk if k)
        return sum(abs(x - y) for p1, p2, k in zip(pa, pb_, pk) if k for x, y in zip(p1, p2)) / (3 * n)

    keep = Image.new("L", size, 255)  # compare the picture only, away from the card's text
    for lay in layers:
        keep.paste(0, (lay.x - 20, lay.y - 20, lay.x + lay.image.width + 20, lay.y + lay.image.height + 20))
    t = tl.beats[1].start  # mid-crossfade
    card, after = vis.frame(0, t), vis.frame(1, t)
    reveal = mad(card, dim_and_vignette(after), keep)
    # the old behaviour for contrast: the card's own push_in, out of step with the next beat's pan
    u = (t - (tl.beats[0].start - 0.2)) / (tl.beats[0].end - tl.beats[0].start + 0.4)
    old = dim_and_vignette(frame_image(src, box_at(*move_boxes("push_in", src.width, src.height, *size), u), *size))
    # 4 levels (of 255) allows the residual drift while the two eased moves are near their ends (measured 2.5);
    # the old misaligned framing of this detailed picture differs by tens (measured 26.7)
    assert reveal < 4.0
    assert mad(old, dim_and_vignette(after), keep) > 5 * 4.0


def test_card_keeps_push_in_when_the_next_beat_is_not_its_picture(make_story):
    from storykit.render.encode import _Visuals
    from storykit.render.motion import move_boxes
    from storykit.timeline import build_timeline
    p = make_story(aspect="16:9", timing=TIMING)
    beats = [Beat(id="b001", kind="card", card=Card(type="chapter", title="Two")),
             Beat(id="b002", kind="card", card=Card(type="term", heading="Term", body="body")),
             Beat(id="b003", kind="image", picture="a field", move="pan_right", hold=2.0, image="i001")]
    p.save_storyboard(Storyboard(script_hash="h", beats=beats))
    _textured_take(p, "b003")
    tl = build_timeline(p)
    vis = _Visuals(p.story, tl.beats, (960, 540))
    _, _, src, moves = vis._material(0)
    assert src is not None and moves == move_boxes("push_in", src.width, src.height, 960, 540)


def test_light_theme_card_text_is_light_over_a_picture_and_ink_on_paper(fake_story):
    from storykit.render.encode import _Visuals
    from storykit.timeline import build_timeline
    p = fake_story(cards={"ink": "#1A1A1A", "paper": "#F4EFE6"})
    tl = build_timeline(p)
    vis = _Visuals(p.story, tl.beats, (540, 960))

    def colour(layer):
        a = layer.image.getchannel("A")
        x, y = next((x, y) for y in range(a.height) for x in range(a.width) if a.getpixel((x, y)) == 255)
        return layer.image.getpixel((x, y))[:3]

    title = vis._material(0)[1][0]  # over the barn picture
    chapter = vis._material(2)[1][-1]  # chapter b003 has no picture: its name on paper
    assert colour(title) == (0xF4, 0xEF, 0xE6)
    assert colour(chapter) == (0x1A, 0x1A, 0x1A)


# --- a stuck ffmpeg never hangs the render ---------------------------------------------------------------

def _stuck(pipe, script):
    """Swap the pipe's ffmpeg for a Python stand-in that misbehaves the way a stuck encoder does."""
    import sys
    pipe._cmd = [sys.executable, "-c", script]
    return pipe


NEVER_READS = "import time\ntime.sleep(60)"                        # stops taking frames
READS_THEN_HANGS = "import sys, time\nsys.stdin.buffer.read()\ntime.sleep(60)"   # takes them all, never finishes


def test_frame_pipe_stops_an_ffmpeg_that_stops_taking_frames(tmp_path):
    out = tmp_path / "o.mp4"
    with pytest.raises(MediaError, match="stopped responding"):
        with _stuck(FramePipe(out, (320, 240), 10, None, stall_s=0.5), NEVER_READS) as pipe:
            for _ in range(20):                           # 230 KB a frame: the first fills the pipe and blocks
                pipe.write(Image.new("RGB", (320, 240)))
    assert pipe._proc.poll() is not None
    assert not out.exists() and not list(tmp_path.glob("*.tmp.mp4"))


def test_frame_pipe_stops_an_ffmpeg_that_never_finishes(tmp_path):
    out = tmp_path / "o.mp4"
    with pytest.raises(MediaError, match="stopped responding"):
        with _stuck(FramePipe(out, (64, 48), 10, None, stall_s=0.5), READS_THEN_HANGS) as pipe:
            pipe.write(Image.new("RGB", (64, 48)))
    assert pipe._proc.poll() is not None
    assert not out.exists() and not list(tmp_path.glob("*.tmp.mp4"))


def test_frame_pipe_uses_the_chosen_aac_encoder(tmp_path, monkeypatch):
    monkeypatch.setattr(encode, "aac_args", lambda: ["-c:a", "aac_at", "-b:a", "192k"])
    cmd = FramePipe(tmp_path / "o.mp4", (64, 48), 10, tmp_path / "a.wav")._cmd
    i = cmd.index("-c:a")
    assert cmd[i:i + 4] == ["-c:a", "aac_at", "-b:a", "192k"]


def test_frame_pipe_error_path_never_hangs_on_a_stuck_ffmpeg(tmp_path):
    out = tmp_path / "o.mp4"
    with pytest.raises(RuntimeError, match="boom"):
        with _stuck(FramePipe(out, (64, 48), 10, None, stall_s=0.5), NEVER_READS) as pipe:
            import os
            fd = pipe._proc.stdin.fileno()
            os.set_blocking(fd, False)
            try:
                while True:                               # fill the OS pipe to the brim
                    os.write(fd, b"\0" * 4096)
            except BlockingIOError:
                pass
            os.set_blocking(fd, True)
            pipe._proc.stdin.write(b"\0" * 100)         # left in Python's buffer: closing must flush it
            raise RuntimeError("boom")
    assert pipe._proc.poll() is not None and not list(tmp_path.glob("*.tmp.mp4"))
