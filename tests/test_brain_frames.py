from pathlib import Path

import pytest
from PIL import Image

import filmkit.brain.frames as frames_module
from filmkit.brain.frames import downsize, frame_label, sample_frames
from filmkit.media import MediaError, make_test_clip


def _make_clip(tmp_path: Path) -> Path:
    clip = tmp_path / "clip.mp4"
    make_test_clip(clip, frames=17, fps=16, width=320, height=192)
    return clip


def _make_png(tmp_path: Path, name: str, size: tuple[int, int]) -> Path:
    path = tmp_path / name
    Image.new("RGB", size, color=(120, 60, 200)).save(path)
    return path


# --- sample_frames -----------------------------------------------------


def test_sample_frames_evenly_spaced_includes_first_and_last(tmp_path):
    clip = _make_clip(tmp_path)
    out_dir = tmp_path / "frames"

    paths = sample_frames(clip, out_dir, count=5, max_px=160)

    assert len(paths) == 5
    assert all(p.exists() for p in paths)
    assert frame_label(paths[0]) == "0.00s"
    assert frame_label(paths[-1]) == "1.00s"
    for p in paths:
        with Image.open(p) as img:
            assert max(img.size) <= 160


def test_sample_frames_count_exceeds_total_returns_all_frames(tmp_path):
    clip = _make_clip(tmp_path)
    out_dir = tmp_path / "frames"

    paths = sample_frames(clip, out_dir, count=50, max_px=160)

    assert len(paths) == 17


def test_sample_frames_count_one_returns_only_last_frame(tmp_path):
    clip = _make_clip(tmp_path)
    out_dir = tmp_path / "frames"

    paths = sample_frames(clip, out_dir, count=1, max_px=160)

    assert len(paths) == 1
    assert frame_label(paths[0]) == "1.00s"


def test_sample_frames_never_upscales(tmp_path):
    clip = _make_clip(tmp_path)
    out_dir = tmp_path / "frames"

    paths = sample_frames(clip, out_dir, count=2, max_px=1000)

    assert len(paths) == 2
    for p in paths:
        with Image.open(p) as img:
            assert img.size == (320, 192)


def test_sample_frames_idempotent_skips_ffmpeg(tmp_path, monkeypatch):
    clip = _make_clip(tmp_path)
    out_dir = tmp_path / "frames"

    first = sample_frames(clip, out_dir, count=5, max_px=160)

    def _boom(cmd):
        raise AssertionError("ffmpeg should not be called on the idempotent path")

    monkeypatch.setattr(frames_module, "_run", _boom)

    second = sample_frames(clip, out_dir, count=5, max_px=160)

    assert second == first
    assert all(p.exists() for p in second)


def test_sample_frames_replaces_stale_files(tmp_path):
    clip = _make_clip(tmp_path)
    out_dir = tmp_path / "frames"
    out_dir.mkdir()
    stale = out_dir / "f00_9.99s.jpg"
    stale.write_bytes(b"not a real jpg")

    paths = sample_frames(clip, out_dir, count=5, max_px=160)

    assert not stale.exists()
    assert len(paths) == 5
    assert all(p.exists() for p in paths)


def test_sample_frames_raises_media_error_on_count_mismatch(tmp_path, monkeypatch):
    clip = _make_clip(tmp_path)
    out_dir = tmp_path / "frames"

    def _no_op(cmd):
        return ""  # pretends ffmpeg succeeded but wrote nothing

    monkeypatch.setattr(frames_module, "_run", _no_op)

    with pytest.raises(MediaError):
        sample_frames(clip, out_dir, count=5, max_px=160)


def test_frame_label_extracts_timestamp():
    assert frame_label(Path("f03_0.94s.jpg")) == "0.94s"


# --- downsize ------------------------------------------------------------


def test_downsize_scales_long_edge_to_max_px(tmp_path):
    src = _make_png(tmp_path, "ref.png", (2000, 1000))
    out_dir = tmp_path / "cache"

    dest = downsize(src, out_dir, max_px=768)

    assert dest == out_dir / "ref_768.jpg"
    with Image.open(dest) as img:
        assert img.size == (768, 384)
        assert img.mode == "RGB"


def test_downsize_does_not_upscale_smaller_image(tmp_path):
    src = _make_png(tmp_path, "small.png", (100, 50))
    out_dir = tmp_path / "cache"

    dest = downsize(src, out_dir, max_px=768)

    with Image.open(dest) as img:
        assert img.size == (100, 50)


def test_downsize_reuses_cached_copy_when_newer_than_source(tmp_path, monkeypatch):
    src = _make_png(tmp_path, "ref.png", (2000, 1000))
    out_dir = tmp_path / "cache"

    first = downsize(src, out_dir, max_px=768)
    assert first.exists()

    def _boom(*args, **kwargs):
        raise AssertionError("Image.open should not be called on a cache hit")

    monkeypatch.setattr(frames_module.Image, "open", _boom)

    second = downsize(src, out_dir, max_px=768)

    assert second == first
