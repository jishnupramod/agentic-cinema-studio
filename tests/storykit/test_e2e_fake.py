"""Whole chain with the fake backends: topic -> script -> storyboard -> cast -> voice -> images -> video."""
import json
import subprocess
from pathlib import Path

import pytest
import yaml
from typer.testing import CliRunner

from storykit.cli import app
from .conftest import FAST_MUSIC
from storykit.project import StoryProject
from storykit.timeline import build_timeline

runner = CliRunner()


@pytest.fixture(autouse=True)
def fakes(monkeypatch):
    for v in ("FILMKIT_FAKE", "FILMKIT_FAKE_VOICE", "FILMKIT_FAKE_BRAIN"):
        monkeypatch.setenv(v, "1")
    monkeypatch.delenv("FILMKIT_FAKE_BRAIN_FAIL", raising=False)


def ok(args):
    r = runner.invoke(app, args)
    assert r.exit_code == 0, f"{args}: {r.output}"
    return r


def ffprobe(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", "-show_format",
                          str(path)], capture_output=True, text=True, check=True).stdout
    return json.loads(out)


def test_topic_to_finished_video(tmp_path):
    d = str(tmp_path / "story")
    ok(["new", d, "--topic", "the fall of a fortress", "--aspect", "9:16", "--minutes", "0.3",
        "--title", "The Fortress"])
    # short cards and pauses keep the full render short
    cfg = yaml.safe_load(open(f"{d}/story.yaml", encoding="utf-8"))
    cfg["timing"] = {"title_s": 0.5, "chapter_s": 0.5, "min_beat_s": 0.5, "crossfade_s": 0.1,
                     "overlay_s": 0.5, "lead_s": 0.1, "gap_s": 0.1, "tail_s": 0.1}
    cfg["music"] = {"enabled": False}  # music is a manual step in make
    Path(f"{d}/story.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")
    ok(["write", "-p", d])
    ok(["board", "-p", d])
    ok(["cast", "--count", "1", "-p", d])
    p = StoryProject.load(d)
    assert p.cast()
    for cid, e in p.cast().items():
        if e.kind != "voice":
            ok(["approve", "sheet", cid, "s001", "-p", d])
        if e.kind != "place":
            ok(["approve", "voice", cid, "a001", "-p", d])
    ok(["make", "-p", d])

    p = StoryProject.load(d)
    video = p.export_dir / "story.mp4"
    info = ffprobe(video)
    v = next(s for s in info["streams"] if s["codec_type"] == "video")
    assert (v["width"], v["height"]) == (1080, 1920)
    num, den = v["r_frame_rate"].split("/")
    assert int(num) / int(den) == 30
    assert any(s["codec_type"] == "audio" for s in info["streams"])
    duration = float(info["format"]["duration"])
    report = (p.export_dir / "report.md").read_text(encoding="utf-8")
    assert report.strip()
    total = build_timeline(p).total
    assert abs(duration - total) <= 1 / 30 + 0.05  # one frame (container rounding allowed)
    assert duration < 40  # fake narration is slow (about 0.6 s a word)
    srt = (p.export_dir / "captions.srt").read_text(encoding="utf-8")
    blocks = [b for b in srt.strip().split("\n\n") if b.strip()]
    assert blocks
    for b in blocks:
        rows = b.splitlines()
        assert rows[0].isdigit() and "-->" in rows[1] and len(rows) >= 3
    assert (p.export_dir / "contact_sheet.png").is_file()
    st = ok(["status", "-p", d])
    assert "sound: no sound yet" in st.output and "next: acs story sound" in st.output  # make leaves sound to you


def test_auto_topic_to_video_and_rerun(tmp_path):
    d = str(tmp_path / "auto")
    ok(["new", d, "--topic", "the fall of a fortress", "--aspect", "9:16", "--minutes", "0.3",
        "--title", "The Fortress"])
    cfg = yaml.safe_load(open(f"{d}/story.yaml", encoding="utf-8"))
    cfg["timing"] = {"title_s": 0.5, "chapter_s": 0.5, "min_beat_s": 0.5, "crossfade_s": 0.1,
                     "overlay_s": 0.5, "lead_s": 0.1, "gap_s": 0.1, "tail_s": 0.1}
    cfg["music"] = dict(FAST_MUSIC)
    Path(f"{d}/story.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")
    r = ok(["auto", d])
    p = StoryProject.load(d)
    assert (p.export_dir / "story.mp4").is_file()
    assert any(s["codec_type"] == "audio" for s in ffprobe(p.export_dir / "story.mp4")["streams"])
    decisions = (p.export_dir / "decisions.md").read_text(encoding="utf-8")
    assert "| sheet |" in decisions and "| voice |" in decisions and "picked" in decisions
    assert "decisions.md" in r.output
    assert "| music |" in decisions and "picked m" in decisions
    report = (p.export_dir / "report.md").read_text(encoding="utf-8")
    assert "See decisions.md" in report and "## Music" in report
    assert "next: acs story export" in ok(["status", "-p", d]).output

    def counts():
        return sorted(str(f.relative_to(p.root)) for f in p.root.rglob("*")
                      if f.is_file() and f.suffix in (".yaml", ".json", ".png", ".wav")
                      and "export" not in f.parts and f.name != "story.yaml")

    before = counts()
    ok(["auto", d])
    assert counts() == before
    assert (p.export_dir / "decisions.md").read_text(encoding="utf-8").count("## Run ") == 2


def test_auto_preview(tmp_path):
    d = str(tmp_path / "prev")
    ok(["new", d, "--topic", "a lighthouse", "--minutes", "0.3"])
    ok(["auto", d, "--preview"])
    assert (Path(d) / "export" / "preview.mp4").is_file()


def _level_db(wav, start, length):
    """Mean volume (dB) of a window of a wav, via ffmpeg volumedetect."""
    err = subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-ss", f"{start:.3f}", "-t", f"{length:.3f}",
                          "-i", str(wav), "-af", "volumedetect", "-f", "null", "-"],
                         capture_output=True, text=True, stdin=subprocess.DEVNULL).stderr
    line = next(ln for ln in err.splitlines() if "mean_volume" in ln)
    return float(line.split("mean_volume:")[1].split("dB")[0])


def test_script_story_with_music_to_resolve_export(tmp_path):
    from urllib.parse import unquote, urlparse
    from xml.etree import ElementTree
    from storykit.music.mix import duck_windows

    d = str(tmp_path / "story")
    src = tmp_path / "script.md"
    src.write_text("# The Fall\n\n## One\n\nThe fortress rose above the strait.\n\n"
                   "## Two\n\nThe river ran red. The siege ended.\n", encoding="utf-8")
    ok(["new", d, "--script", str(src), "--title", "The Fall", "--aspect", "9:16"])
    ok(["board", "-p", d])
    cfg = yaml.safe_load(open(f"{d}/story.yaml", encoding="utf-8"))
    cfg["timing"] = {"title_s": 3.0, "chapter_s": 3.0, "min_beat_s": 0.5, "crossfade_s": 0.1,
                     "overlay_s": 0.5, "lead_s": 0.1, "gap_s": 0.1, "tail_s": 0.1}
    cfg["music"] = dict(FAST_MUSIC)
    Path(f"{d}/story.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")
    ok(["cast", "--count", "1", "-p", d])
    p = StoryProject.load(d)
    for cid, e in p.cast().items():
        if e.kind != "voice":
            ok(["approve", "sheet", cid, "s001", "-p", d])
        if e.kind != "place":
            ok(["approve", "voice", cid, "a001", "-p", d])
    ok(["voice", "-p", d])
    ok(["images", "-p", d])
    ok(["music", "-p", d])
    for cue in ("c01", "c02"):
        ok(["approve", "music", cue, "m001", "-p", d])
    ok(["render", "-p", d])

    p = StoryProject.load(d)
    video = p.export_dir / "story.mp4"
    assert video.is_file()
    tl = build_timeline(p)
    wins = duck_windows(tl)
    assert wins
    # music level inside the first long duck window versus the first card, away from fades and crossfades
    wav = tmp_path / "audio.wav"
    subprocess.run(["ffmpeg", "-nostdin", "-y", "-loglevel", "error", "-i", str(video), "-vn", "-ac", "1",
                    str(wav)], check=True, stdin=subprocess.DEVNULL)
    ws, we = next((s, e) for s, e in wins if e - s >= 1.5)
    ducked = _level_db(wav, ws + 0.5, we - ws - 1.0)
    open_ = _level_db(wav, 1.8, max(0.5, min(ws - 0.3, 3.0) - 1.8))
    assert open_ - ducked >= 6, (open_, ducked, wins)

    ok(["export", "-p", d])
    res = p.export_dir / "resolve"
    assert (res / "music" / "c01.wav").is_file() and (res / "music" / "c02.wav").is_file()
    beats = p.storyboard().beats
    clips = [f for f in (res / "clips").rglob("*") if f.is_file()] if (res / "clips").is_dir() else []
    assert len(clips) >= len(beats)
    for b in beats:
        assert any(b.id in c.name for c in clips), b.id
    root = ElementTree.parse(res / "timeline.fcpxml").getroot()
    srcs = [r.get("src") for r in root.iter("media-rep")]
    assert srcs
    for s in srcs:
        assert Path(unquote(urlparse(s).path)).is_file(), s
