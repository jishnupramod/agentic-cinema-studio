from __future__ import annotations

import functools
import json
import re
import subprocess
import sys
from fractions import Fraction
from pathlib import Path

ENCODE_STALL_S = 180.0   # an ffmpeg that makes no progress for this long is stuck, not slow
AAC_BITRATE = "192k"


class MediaError(Exception):
    pass


def stalled_message(seconds: float) -> str:
    return (f"ffmpeg stopped responding (no progress for {seconds:.0f} seconds), so it was stopped. Try again; "
            "if it happens again, update ffmpeg (brew upgrade ffmpeg).")


@functools.lru_cache(maxsize=None)
def _encoders() -> str:
    try:
        return subprocess.run(["ffmpeg", "-hide_banner", "-encoders"], capture_output=True, text=True,
                              stdin=subprocess.DEVNULL, timeout=30).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def aac_args() -> list[str]:
    """The AAC audio encoder for a finished video: macOS's own (AudioToolbox) when this ffmpeg has it, since
    ffmpeg 9.1's built-in encoder can spin forever on some audio; ffmpeg's built-in one everywhere else."""
    at = sys.platform == "darwin" and re.search(r"^\s*A\S*\s+aac_at\s", _encoders(), re.M)
    return ["-c:a", "aac_at" if at else "aac", "-b:a", AAC_BITRATE]


def _run(cmd: list[str]) -> str:
    try:
        return subprocess.run(cmd, check=True, capture_output=True, text=True).stdout
    except FileNotFoundError as e:
        raise MediaError(f"{cmd[0]} not found on PATH") from e
    except subprocess.CalledProcessError as e:
        raise MediaError(f"{cmd[0]} failed: {e.stderr.strip()[-500:]}") from e


def extract_last_frame(video: Path, out_png: Path) -> None:
    # Decode the final second and keep overwriting one image; the last write is the last frame.
    _run(["ffmpeg", "-y", "-loglevel", "error", "-sseof", "-1", "-i", str(video),
          "-update", "1", "-frames:v", "100000", str(out_png)])
    if not out_png.exists():
        raise MediaError(f"could not extract last frame from {video}")


def probe_video(video: Path) -> tuple[int, float]:
    out = _run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_frames",
                "-show_entries", "stream=nb_read_frames,r_frame_rate", "-of", "json", str(video)])
    stream = json.loads(out)["streams"][0]
    return int(stream["nb_read_frames"]), float(Fraction(stream["r_frame_rate"]))


def probe_audio(path: Path) -> float:
    out = _run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                "-of", "json", str(path)])
    return float(json.loads(out)["format"]["duration"])


def probe_audio_rate(path: Path) -> int:
    out = _run(["ffprobe", "-v", "error", "-select_streams", "a:0",
                "-show_entries", "stream=sample_rate", "-of", "json", str(path)])
    return int(json.loads(out)["streams"][0]["sample_rate"])


def make_test_clip(path: Path, frames: int, fps: int, width: int, height: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    _run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi",
          "-i", f"testsrc=size={width}x{height}:rate={fps}",
          "-frames:v", str(frames), "-pix_fmt", "yuv420p", str(path)])
