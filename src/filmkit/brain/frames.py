"""Frame sampling and image downsizing for reviewer input.

`sample_frames` pulls evenly spaced frames out of a rendered clip (always
including the first and last frame) with a single ffmpeg call, scaled so the
long edge never exceeds a cap and never upscaled. `downsize` produces a
cached, size-capped JPEG copy of a still image (a reference or keyframe) for
the same purpose. Both are read by a reviewer model, so neither ever hands it
an upscaled image.
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image

from ..media import MediaError, _run, probe_video

_TEMP_PREFIX = "_sample_tmp_"


def _sample_indices(total_frames: int, count: int) -> list[int]:
    k = min(count, total_frames)
    if k <= 1:
        return [total_frames - 1] if k == 1 else []
    return sorted({round(i * (total_frames - 1) / (k - 1)) for i in range(k)})


def _frame_name(pos: int, index: int, fps: float) -> str:
    return f"f{pos:02d}_{index / fps:.2f}s.jpg"


def _scale_filter(max_px: int) -> str:
    # Long edge capped at max_px, aspect preserved, never upscaled (min()),
    # -2 keeps the short edge even for the encoder.
    return (
        f"scale=w='if(gt(iw,ih),min(iw,{max_px}),-2)':"
        f"h='if(gt(iw,ih),-2,min(ih,{max_px}))'"
    )


def sample_frames(video: Path, out_dir: Path, count: int, max_px: int) -> list[Path]:
    """Extract `min(count, total_frames)` evenly spaced frames from `video`.

    Always includes frame 0 and the last frame. Frames are scaled so the long
    edge is at most `max_px` (never upscaled) and saved as
    `f<NN>_<seconds:.2f>s.jpg` in index order. Idempotent: if `out_dir`
    already holds exactly the expected file names, ffmpeg is not invoked.
    Raises `MediaError` if ffmpeg fails or does not produce the expected
    number of frames.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    total_frames, fps = probe_video(video)
    indices = _sample_indices(total_frames, count)

    expected_names = [_frame_name(pos, idx, fps) for pos, idx in enumerate(indices)]
    expected_paths = [out_dir / name for name in expected_names]

    existing = sorted(out_dir.glob("f*.jpg"))
    if {p.name for p in existing} == set(expected_names):
        return expected_paths

    for stale in existing:
        stale.unlink()
    for leftover in out_dir.glob(f"{_TEMP_PREFIX}*.jpg"):
        leftover.unlink()

    if not indices:
        return []

    select_expr = "+".join(f"eq(n,{idx})" for idx in indices)
    vf = f"select='{select_expr}',{_scale_filter(max_px)}"
    temp_pattern = out_dir / f"{_TEMP_PREFIX}%03d.jpg"
    _run([
        "ffmpeg", "-y", "-loglevel", "error", "-i", str(video),
        "-vf", vf, "-fps_mode", "vfr", "-q:v", "2", str(temp_pattern),
    ])

    temp_files = sorted(out_dir.glob(f"{_TEMP_PREFIX}*.jpg"))
    if len(temp_files) != len(indices):
        for f in temp_files:
            f.unlink()
        raise MediaError(
            f"expected {len(indices)} sampled frame(s) from {video}, got {len(temp_files)}"
        )

    for temp_file, final_path in zip(temp_files, expected_paths):
        temp_file.rename(final_path)

    return expected_paths


def frame_label(path: Path) -> str:
    """Return the timestamp part of a sampled frame's file name, e.g. "0.94s"."""
    return path.stem.split("_", 1)[1]


def downsize(image: Path, out_dir: Path, max_px: int) -> Path:
    """Save a Pillow copy of `image` with its long edge capped at `max_px`
    (never upscaled), as RGB JPEG at `<out_dir>/<stem>_<max_px>.jpg`.

    Reused without reprocessing if the destination already exists and is at
    least as new as the source.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    dest = out_dir / f"{image.stem}_{max_px}.jpg"
    if dest.exists() and dest.stat().st_mtime >= image.stat().st_mtime:
        return dest

    with Image.open(image) as img:
        img = img.convert("RGB")
        width, height = img.size
        long_edge = max(width, height)
        if long_edge > max_px:
            scale = max_px / long_edge
            new_size = (max(1, round(width * scale)), max(1, round(height * scale)))
            img = img.resize(new_size, Image.LANCZOS)
        img.save(dest, "JPEG")

    return dest
