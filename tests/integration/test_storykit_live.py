"""Live checks of storykit's real paths: the 2511 image template in ComfyUI, the `claude` CLI as writer and
image checker, and VoiceStudio for a narrated line. Every other storykit test uses fakes.

Opt-in only (markers comfy / claude / voicestudio, deselected by default via addopts). Each test skips
outright when its service is unreachable or the CLI is missing. Everything lives under tmp_path; films/ and
stories/ are never touched.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import httpx
import pytest
import yaml
from PIL import Image

from filmkit.audio.voices import VoiceSpec, approve_audition_at, save_voice_at
from filmkit.audio.voicestudio import VoiceStudioBackend
from filmkit.backends.comfy import ComfyBackend
from filmkit.brain.runner import ClaudeRunner
from filmkit.comfy.client import ComfyClient
from filmkit.comfy.templates import BUILTIN_DIR
from storykit.brain.image_check import ClaudeImageChecker, ImageVerdict
from storykit.brain.writer import ClaudeWriter, check_draft
from storykit.cast import STORY_HINTS, audition_voice
from storykit.images import draw_beat
from storykit.models import Beat, CastEntry, Line, Story, Storyboard
from storykit.project import StoryProject
from storykit.voice import speak_line

COMFY_URL = os.environ.get("FILMKIT_COMFY_URL", "http://127.0.0.1:8188")
VOICESTUDIO_URL = "http://127.0.0.1:3900"
FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "brain"


def _story(root: Path, **fields) -> StoryProject:
    root.mkdir(parents=True, exist_ok=True)
    (root / "story.yaml").write_text(
        yaml.safe_dump({"title": "Live Check", **fields}, sort_keys=False), encoding="utf-8")
    return StoryProject.load(root)


def _reachable(url: str) -> bool:
    try:
        return httpx.get(url, timeout=5.0).status_code < 500
    except httpx.TransportError:
        return False


@pytest.mark.comfy
def test_2511_draws_a_beat_at_double_size(tmp_path):
    if not _reachable(f"{COMFY_URL}/system_stats"):
        pytest.skip(f"ComfyUI not reachable at {COMFY_URL}")
    p = _story(tmp_path / "story", images={"template": "qwen_edit_2511_lightning_2x"},
               style="flat 2D animation, bold outlines", comfy_url=COMFY_URL)
    p.write_cast_if_absent("fort", CastEntry(kind="place", name="The Fort", description="a stone fortress"))
    p.set_cast_sheet("fort", "s001")
    p.sheet_path("fort").parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", p.story.sheet_size(), (150, 140, 120)).save(p.sheet_path("fort"))
    p.save_storyboard(Storyboard(script_hash="h", beats=[
        Beat(id="b001", kind="image", picture="A stone fortress on a hill at dawn", cast=["fort"], hold=2.0)]))

    backend = ComfyBackend(ComfyClient(p.story.comfy_url, timeout_s=1800), [BUILTIN_DIR])
    assert [x.message for x in backend.check([p.story.images.template])] == []
    out = draw_beat(p, backend, None, "b001", budget=1)

    assert out.flag == "ok", out
    beat = next(b for b in p.storyboard().beats if b.id == "b001")
    with Image.open(p.beat_images_dir("b001") / f"{beat.image}.png") as img:
        assert img.size == (2048, 1152)


@pytest.mark.claude
def test_writer_and_image_checker(tmp_path):
    if shutil.which("claude") is None:
        pytest.skip("claude CLI not on PATH")
    p = _story(tmp_path / "story", minutes=0.3, aspect="9:16")
    runner = ClaudeRunner(model=p.story.brain.model, timeout_s=p.story.brain.timeout_s,
                          log_dir=p.root / "logs/brain", add_dirs=[p.root], effort=p.story.brain.effort)

    raw = ClaudeWriter(runner).write("the invention of the transistor", p.story, None)
    parsed, problems = check_draft(raw, p.story)
    assert problems == [] and parsed is not None
    urls = [s.get("url", "") for s in raw["sources"]]
    assert any(u.startswith("https://") for u in urls), urls

    story = Story(title="Live Check", style="flat 2D animation, bold outlines")
    beat = Beat(id="b001", kind="image", picture="A single red circle in the middle of the frame",
                cast=["circle"], hold=2.0)
    sheet_entry = CastEntry(kind="character", name="Circle", description="a single red circle")
    verdict = ClaudeImageChecker(runner, story.images.review_px).check(
        story, beat, FIXTURES / "take.png", [(sheet_entry, FIXTURES / "ref.png")],
        "flat 2D animation. A single red circle in the middle of the frame.")
    assert isinstance(verdict, ImageVerdict)
    assert verdict.verdict in ("pass", "fail")
    print(f"\nverdict={verdict.verdict!r} rationale={verdict.rationale!r}")


@pytest.mark.voicestudio
def test_narrator_line_passes(tmp_path):
    if not _reachable(f"{VOICESTUDIO_URL}/engines/tts"):
        pytest.skip(f"VoiceStudio app not reachable at {VOICESTUDIO_URL}")
    p = _story(tmp_path / "story")
    p.write_cast_if_absent("narrator", CastEntry(kind="voice", name="Narrator"))
    line = "The sea is very far from here."
    p.save_storyboard(Storyboard(script_hash="h", beats=[
        Beat(id="b001", kind="image", picture="A shoreline at dusk",
             lines=[Line(speaker="narrator", text=line)])]))
    backend = VoiceStudioBackend(VOICESTUDIO_URL, timeout_s=p.story.voice.timeout_s)

    save_voice_at(p.voice_dir("narrator"), VoiceSpec(description="calm middle-aged man, documentary narrator"))
    records = audition_voice(p, backend, "narrator", count=1)
    assert len(records) == 1
    approve_audition_at(p.voice_dir("narrator"), "narrator", records[0].audition_id, hints=STORY_HINTS)

    out = speak_line(p, backend, "b001", 1)
    assert out.flag == "ok", out
    assert (p.line_dir("b001", 1) / f"{out.picked}.wav").is_file()


@pytest.mark.comfy
def test_ace_step_cue_becomes_a_level_bed(tmp_path):
    from filmkit.comfy.templates import BUILTIN_DIR as TEMPLATES
    from storykit.music.backend import ComfyMusicBackend, MusicJob
    from storykit.music.prep import duration_of, level_bed, trim_silence
    from storykit.render.encode import measure_loudness

    if not _reachable(f"{COMFY_URL}/system_stats"):
        pytest.skip(f"ComfyUI not reachable at {COMFY_URL}")
    backend = ComfyMusicBackend(ComfyClient(COMFY_URL, timeout_s=1800), [TEMPLATES])
    problems = backend.check("ace_step_15_turbo")
    if problems:
        pytest.skip(f"ACE-Step not ready: {problems}")
    raw = backend.generate(MusicJob(tags="calm documentary underscore, soft felt piano", bpm=80, key="D minor",
                                    seconds=20, seed=7, out_dir=tmp_path, stem="live"), "ace_step_15_turbo")
    trimmed = tmp_path / "trimmed.wav"
    trim_silence(raw, trimmed, silence_db=-45.0)
    bed = tmp_path / "bed.wav"
    level_bed(trimmed, bed, bed_lufs=-24.0)
    assert duration_of(bed) >= 10
    m = measure_loudness(bed)
    assert m is not None and abs(m["input_i"] - (-24.0)) <= 2, m
    print(f"\nbed {duration_of(bed):.1f}s, {m['input_i']:.1f} LUFS")


@pytest.mark.voicestudio
def test_vocal_check_hears_no_words_in_a_tone(tmp_path):
    import subprocess
    from storykit.music.prep import to_check_wav

    if not _reachable(f"{VOICESTUDIO_URL}/engines/tts"):
        pytest.skip(f"VoiceStudio app not reachable at {VOICESTUDIO_URL}")
    tone = tmp_path / "tone.wav"
    subprocess.run(["ffmpeg", "-nostdin", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                    "sine=frequency=220:duration=8", str(tone)], check=True, stdin=subprocess.DEVNULL)
    check = tmp_path / "check.wav"
    to_check_wav(tone, check)
    backend = VoiceStudioBackend(VOICESTUDIO_URL, timeout_s=300)
    words = backend.transcribe(check, "en").split()
    assert len(words) <= 3, words
