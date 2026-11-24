import subprocess
from pathlib import Path

import pytest
from PIL import Image
from filmkit.media import (
    MediaError,
    extract_last_frame,
    make_test_clip,
    probe_audio,
    probe_audio_rate,
    probe_video,
)


def test_clip_probe_and_last_frame(tmp_path):
    clip = tmp_path / "c.mp4"
    make_test_clip(clip, frames=17, fps=16, width=320, height=192)
    frames, fps = probe_video(clip)
    assert frames == 17 and abs(fps - 16) < 0.01
    out = tmp_path / "last.png"
    extract_last_frame(clip, out)
    assert Image.open(out).size == (320, 192)


def test_probe_audio_duration(tmp_path):
    wav = tmp_path / "a.wav"
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi",
         "-i", "anullsrc=r=24000:cl=mono", "-t", "1.5", str(wav)],
        check=True)
    assert abs(probe_audio(wav) - 1.5) < 0.05


def test_probe_audio_missing_file_raises():
    with pytest.raises(MediaError):
        probe_audio(Path("/no/such/file.wav"))


def test_probe_audio_rate(tmp_path):
    wav = tmp_path / "a.wav"
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi",
         "-i", "anullsrc=r=22050:cl=mono", "-t", "1", str(wav)],
        check=True)
    assert probe_audio_rate(wav) == 22050


def test_probe_audio_rate_missing_file_raises():
    with pytest.raises(MediaError):
        probe_audio_rate(Path("/no/such/file.wav"))


# --- AAC encoder choice --------------------------------------------------------------------------------

ENCODERS_WITH_AT = """Encoders:
 A....D aac                  AAC (Advanced Audio Coding)
 A..... aac_at               aac (AudioToolbox) (codec aac)
"""
ENCODERS_PLAIN = """Encoders:
 A....D aac                  AAC (Advanced Audio Coding)
"""


@pytest.mark.parametrize("platform,listing,codec", [
    ("darwin", ENCODERS_WITH_AT, "aac_at"),     # macOS's own encoder: ffmpeg 9.1's built-in one can spin forever
    ("darwin", ENCODERS_PLAIN, "aac"),          # an ffmpeg built without AudioToolbox
    ("darwin", "", "aac"),                      # ffmpeg missing or the listing failed
    ("linux", ENCODERS_WITH_AT, "aac"),         # only macOS has AudioToolbox
])
def test_aac_args_prefers_audiotoolbox_on_macos(monkeypatch, platform, listing, codec):
    from filmkit import media
    monkeypatch.setattr(media.sys, "platform", platform)
    monkeypatch.setattr(media, "_encoders", lambda: listing)
    assert media.aac_args() == ["-c:a", codec, "-b:a", "192k"]


def test_encoders_survive_a_missing_ffmpeg(monkeypatch):
    from filmkit import media
    media._encoders.cache_clear()
    monkeypatch.setenv("PATH", "/nonexistent")
    try:
        assert media._encoders() == ""
    finally:
        media._encoders.cache_clear()
