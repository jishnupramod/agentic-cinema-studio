from __future__ import annotations

import math
import re
import struct
import subprocess
import wave
from pathlib import Path
from types import SimpleNamespace

import pytest

from filmkit.media import probe_audio_rate
from storykit.models import Beat, Line, MusicConfig
from storykit.music import mix
from storykit.music.mix import (HEADROOM_DB, LEAD_S, MERGE_S, RAMP_S, TAIL_S, build_music_track, duck_windows, envelope_value,
                                mix_with_voice, write_envelope)
from storykit.music.plan import CueSpan, bed_need
from storykit.music.prep import duration_of
from storykit.timeline import PlacedBeat, PlacedLine, Timeline

RATE = 48000


def timeline(lines: list[tuple[float, float]], total: float, spoken: bool = True) -> Timeline:
    placed = [PlacedLine(n=i + 1, start=s, duration=d, file=Path("x.wav") if spoken else None, text="t")
              for i, (s, d) in enumerate(lines)]
    beat = Beat(id="b001", kind="image", picture="p", hold=1.0)
    return Timeline(beats=[PlacedBeat(beat=beat, start=0.0, end=total, lines=placed, image=None)], total=total)


def test_duck_windows_pad_and_clip():
    w = duck_windows(timeline([(0.1, 1.0), (8.0, 1.9)], 10.0))
    assert w == [pytest.approx((0.0, 1.1 + TAIL_S)), pytest.approx((8.0 - LEAD_S, 10.0))]


def test_duck_windows_merge_close():
    # gap between padded windows = 0.5 < MERGE_S -> one window
    close = duck_windows(timeline([(2.0, 1.0), (3.0 + TAIL_S + LEAD_S + 0.5, 1.0)], 30.0))
    assert len(close) == 1
    far = duck_windows(timeline([(2.0, 1.0), (3.0 + TAIL_S + LEAD_S + MERGE_S + 0.1, 1.0)], 30.0))
    assert len(far) == 2


def test_duck_windows_ignores_unspoken():
    assert duck_windows(timeline([(1.0, 1.0)], 5.0, spoken=False)) == []


def test_envelope_value():
    win = [(4.0, 6.0)]
    g = 10 ** (-12 / 20)
    assert envelope_value(0.0, win, 12) == 1.0
    assert envelope_value(5.0, win, 12) == pytest.approx(g)
    assert envelope_value(4.0, win, 12) == pytest.approx(g)
    assert envelope_value(6.0, win, 12) == pytest.approx(g)
    # gain-linear ramps outside the window, half way is the mean of the two gains
    assert envelope_value(4.0 - RAMP_S / 2, win, 12) == pytest.approx((1 + g) / 2)
    assert envelope_value(6.0 + RAMP_S / 2, win, 12) == pytest.approx((1 + g) / 2)
    assert envelope_value(4.0 - RAMP_S, win, 12) == pytest.approx(1.0)
    assert envelope_value(6.0 + RAMP_S + 1, win, 12) == 1.0


def test_envelope_edges_inside_window():
    g = 10 ** (-12 / 20)
    assert envelope_value(0.0, [(0.0, 2.0)], 12) == pytest.approx(g)
    assert envelope_value(10.0, [(8.0, 10.0)], 12) == pytest.approx(g)
    assert envelope_value(10.0, [], 12) == 1.0


def test_write_envelope(tmp_path):
    path = tmp_path / "env.wav"
    write_envelope(path, [(1.0, 2.0)], 4.0, 12.0)
    with wave.open(str(path), "rb") as w:
        assert w.getnchannels() == 1 and w.getsampwidth() == 2 and w.getframerate() == 1000
        assert w.getnframes() == 4000
        s = struct.unpack("<4000h", w.readframes(4000))
    assert s[0] == 32767 or s[0] >= 32766
    assert s[1500] == round(32767 * 10 ** (-12 / 20))


def tone(path: Path, freq: int, seconds: float) -> Path:
    subprocess.run(["ffmpeg", "-nostdin", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                    f"sine=frequency={freq}:sample_rate={RATE}:duration={seconds}", "-ac", "2", str(path)],
                   check=True, stdin=subprocess.DEVNULL)
    return path


def rms_db(wav: Path, start: float, dur: float, freq: int | None = None) -> float:
    flt = f"atrim={start}:{start + dur}"
    if freq:
        flt += f",bandpass=f={freq}:width_type=h:w=60"
    r = subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-i", str(wav), "-af",
                        flt + ",astats=metadata=0:measure_overall=RMS_level:measure_perchannel=none", "-f", "null", "-"],
                       capture_output=True, text=True, stdin=subprocess.DEVNULL)
    m = re.findall(r"RMS level dB: (-?[\d.inf]+)", r.stderr)
    return float(m[-1].replace("inf", "999")) if m else -999.0


def project():
    return SimpleNamespace(story=SimpleNamespace(music=MusicConfig()))


def test_build_music_track_crossfade(tmp_path, monkeypatch):
    beds = {"c01": tone(tmp_path / "a.wav", 220, 7), "c02": tone(tmp_path / "b.wav", 880, 8)}
    monkeypatch.setattr(mix, "cue_audio", lambda p, cid, span, cfg: beds.get(cid))
    spans = [CueSpan("c01", "One", 0.0, 6.0, last=False), CueSpan("c02", "Two", 6.0, 12.0, first=False)]
    dst = tmp_path / "music.wav"
    missing = build_music_track(project(), timeline([], 12.0), spans, dst, tmp_path / "work")
    assert missing == []
    assert probe_audio_rate(dst) == RATE
    assert abs(duration_of(dst) - 12.0) < 1 / 30
    with wave.open(str(dst), "rb") as w:
        assert w.getnchannels() == 2
    # boundary region: both tones present
    assert rms_db(dst, 5.7, 0.6, 220) > -40 and rms_db(dst, 5.7, 0.6, 880) > -40
    # well inside each cue only its own tone
    assert rms_db(dst, 3.0, 0.5, 220) > -30 and rms_db(dst, 3.0, 0.5, 880) < -40
    assert rms_db(dst, 8.0, 0.5, 880) > -30 and rms_db(dst, 8.0, 0.5, 220) < -40
    # fade in at start and fade out at the end
    assert rms_db(dst, 0.0, 0.2) < rms_db(dst, 3.0, 0.2) - 10
    assert rms_db(dst, 11.8, 0.2) < rms_db(dst, 9.0, 0.2) - 10


def three_cues(tmp_path, monkeypatch, middle_s: float) -> Path:
    """c01 0-6 s, c02 6-12 s, c03 12-18 s, each a different tone; c01 and c03 get exactly their bed need,
    c02 gets `middle_s` seconds. Returns the built track."""
    spans = [CueSpan("c01", "One", 0.0, 6.0, last=False), CueSpan("c02", "Two", 6.0, 12.0, first=False, last=False),
             CueSpan("c03", "Three", 12.0, 18.0, first=False)]
    freqs = {"c01": 220, "c02": 550, "c03": 880}
    beds = {s.id: tone(tmp_path / f"{s.id}-{middle_s}.wav", freqs[s.id], middle_s if s.id == "c02" else bed_need(s))
            for s in spans}
    monkeypatch.setattr(mix, "cue_audio", lambda p, cid, span, cfg: beds.get(cid))
    dst = tmp_path / f"music-{middle_s}.wav"
    assert build_music_track(project(), timeline([], 18.0), spans, dst, tmp_path / "w") == []
    return dst


def test_middle_bed_as_long_as_its_need_has_no_dip_at_the_boundaries(tmp_path, monkeypatch):
    dst = three_cues(tmp_path, monkeypatch, bed_need(CueSpan("c02", "Two", 6.0, 12.0, first=False, last=False)))
    steady = rms_db(dst, 9.0, 0.2)
    for t in (4.8, 5.0, 5.4, 5.8, 6.0, 6.2, 6.6, 10.8, 11.0, 11.2, 11.6, 12.0, 12.4, 12.8):
        assert rms_db(dst, t, 0.2) == pytest.approx(steady, abs=1.0), t
    # the same middle bed cut to its bare span leaves a hole before the next chapter
    short = three_cues(tmp_path, monkeypatch, 6.0)
    assert rms_db(short, 11.0, 0.2) < steady - 6


def test_build_music_track_missing_cue(tmp_path, monkeypatch):
    beds = {"c01": tone(tmp_path / "a.wav", 220, 7)}
    monkeypatch.setattr(mix, "cue_audio", lambda p, cid, span, cfg: beds.get(cid))
    spans = [CueSpan("c01", "One", 0.0, 6.0, last=False), CueSpan("c02", "Two", 6.0, 12.0, first=False)]
    dst = tmp_path / "music.wav"
    assert build_music_track(project(), timeline([], 12.0), spans, dst, tmp_path / "w") == ["c02"]
    assert abs(duration_of(dst) - 12.0) < 1 / 30
    assert rms_db(dst, 9.0, 0.5) < -60
    assert rms_db(dst, 3.0, 0.5, 220) > -30


def test_build_music_track_all_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(mix, "cue_audio", lambda *a: None)
    spans = [CueSpan("c01", "One", 0.0, 4.0)]
    dst = tmp_path / "m.wav"
    assert build_music_track(project(), timeline([], 4.0), spans, dst, tmp_path / "w") == ["c01"]
    assert abs(duration_of(dst) - 4.0) < 1 / 30


def test_mix_with_voice(tmp_path):
    music = tone(tmp_path / "m.wav", 220, 4)
    voice = tmp_path / "v.wav"
    subprocess.run(["ffmpeg", "-nostdin", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                    f"sine=frequency=1000:sample_rate={RATE}:duration=4", "-ac", "1", "-af", "volume=0.1", str(voice)],
                   check=True, stdin=subprocess.DEVNULL)
    env = tmp_path / "env.wav"
    write_envelope(env, [(1.0, 2.0)], 4.0, 12.0)
    dst = tmp_path / "out.wav"
    mix_with_voice(voice, music, env, dst)
    with wave.open(str(dst), "rb") as w:
        assert (w.getnchannels(), w.getsampwidth(), w.getframerate()) == (1, 2, RATE)
    assert abs(duration_of(dst) - 4.0) < 1 / 30
    ducked = rms_db(dst, 1.4, 0.4, 220)
    open_ = rms_db(dst, 3.2, 0.4, 220)
    assert open_ - ducked == pytest.approx(12.0, abs=1.0)
    # levels are summed, not halved: the voice keeps its own level less the headroom the loudnorm gives back
    assert rms_db(dst, 3.2, 0.4, 1000) == pytest.approx(rms_db(voice, 3.2, 0.4, 1000) - HEADROOM_DB, abs=1.0)
    # identical channels fold to mono at 0.707*(L+R): +3 dB, then the headroom
    assert open_ == pytest.approx(rms_db(music, 3.2, 0.4, 220) + 3.0 - HEADROOM_DB, abs=0.5)


def test_render_ducks_music_under_speech(voiced, tmp_path):
    from typer.testing import CliRunner
    from storykit.cli import app
    from storykit.project import StoryProject
    from storykit.render.encode import render_story
    from storykit.music.mix import duck_windows
    from storykit.timeline import build_timeline

    d = voiced
    runner = CliRunner()
    for args in (["music", "-p", str(d)], ["approve", "music", "c01", "m001", "-p", str(d)],
                 ["approve", "music", "c02", "m001", "-p", str(d)]):
        r = runner.invoke(app, args)
        assert r.exit_code == 0, r.output
    p = StoryProject.load(d)
    res = render_story(p, preview=True)
    assert res.music_missing == []
    tl = build_timeline(p, allow_missing=True)
    wins = duck_windows(tl)
    total = tl.total
    # a probe window fully inside the longest duck window, and one in the widest un-ducked stretch
    inside = max(wins, key=lambda w: w[1] - w[0])
    probe = 0.2
    t_in = (inside[0] + inside[1]) / 2 - probe / 2
    edges = [0.0, *[x for w in wins for x in w], total]
    gaps = [(edges[i] + RAMP_S, edges[i + 1] - RAMP_S) for i in range(0, len(edges) - 1, 2)]
    # keep clear of the start fade-in and the end fade-out, and of the chapter crossfade
    gap = max(((max(a, 1.6), min(b, total - 3.1)) for a, b in gaps), key=lambda g: g[1] - g[0])
    assert gap[1] - gap[0] > probe, (wins, total)
    t_out = (gap[0] + gap[1]) / 2 - probe / 2
    wav = tmp_path / "out.wav"
    subprocess.run(["ffmpeg", "-nostdin", "-y", "-loglevel", "error", "-i", str(res.video), "-vn", "-ac", "1",
                    str(wav)], check=True, stdin=subprocess.DEVNULL)
    under, clear = rms_db(wav, t_in, probe), rms_db(wav, t_out, probe)
    print(f"duck depth measured: {clear - under:.2f} dB (configured 12)")
    assert clear - under >= 8.0
