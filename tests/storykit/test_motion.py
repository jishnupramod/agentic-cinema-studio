import math

import pytest
from PIL import Image

from storykit.render.motion import (
    PAN_SCALE, Box, affine_for, base_box, box_at, crossfade_alpha, ease, frame_image, move_boxes, progress,
)


def test_ease():
    assert ease(0) == 0
    assert ease(1) == pytest.approx(1)
    assert ease(0.5) == pytest.approx(0.5)
    assert ease(-3) == 0 and ease(9) == pytest.approx(1)


def test_base_box_landscape_source_portrait_out():
    b = base_box(1920, 1080, 1080, 1920)
    assert b.h == 1080 and b.w == pytest.approx(1080 * 1080 / 1920)
    assert (b.cx, b.cy) == (960, 540)


def test_base_box_portrait_source_landscape_out():
    b = base_box(1080, 1920, 1920, 1080)
    assert b.w == 1080 and b.h == pytest.approx(1080 * 1080 / 1920)
    assert (b.cx, b.cy) == (540, 960)


def inside(b, sw, sh):
    return b.cx - b.w / 2 >= -1e-9 and b.cx + b.w / 2 <= sw + 1e-9 and b.cy - b.h / 2 >= -1e-9 and b.cy + b.h / 2 <= sh + 1e-9


@pytest.mark.parametrize("src,out", [((1920, 1080), (1920, 1080)), ((1920, 1080), (1080, 1920)), ((1080, 1920), (1920, 1080))])
@pytest.mark.parametrize("move", ["push_in", "pull_out", "still", "pan_left", "pan_right", "pan_up", "pan_down"])
def test_moves_inside_source(move, src, out):
    a, b = move_boxes(move, *src, *out)
    assert inside(a, *src) and inside(b, *src)


def test_zoom_factors():
    base = base_box(1920, 1080, 1920, 1080)
    a, b = move_boxes("push_in", 1920, 1080, 1920, 1080)
    assert a.w == pytest.approx(base.w) and b.w == pytest.approx(base.w / 1.12)
    a, b = move_boxes("pull_out", 1920, 1080, 1920, 1080)
    assert a.w == pytest.approx(base.w / 1.12) and b.w == pytest.approx(base.w)
    a, b = move_boxes("still", 1920, 1080, 1920, 1080)
    assert a == b and a.w == pytest.approx(base.w / 1.04)
    assert (b.cx, b.cy) == (960, 540)


def test_pan_directions():
    for move, axis, sign in [("pan_left", "cx", -1), ("pan_right", "cx", 1), ("pan_up", "cy", -1), ("pan_down", "cy", 1)]:
        a, b = move_boxes(move, 1920, 1080, 1080, 1920)
        base = base_box(1920, 1080, 1080, 1920)
        assert a.w == pytest.approx(base.w / PAN_SCALE)
        assert (getattr(b, axis) - getattr(a, axis)) * sign > 0


def test_pan_travel_unclamped():
    # portrait out of a wide source: plenty of room, travel is ±0.08*src/2
    a, b = move_boxes("pan_right", 1920, 1080, 1080, 1920)
    assert a.cx == pytest.approx(960 - 0.04 * 1920) and b.cx == pytest.approx(960 + 0.04 * 1920)
    assert a.cy == b.cy == 540


def test_box_at():
    a, b = Box(0, 0, 10, 10), Box(10, 20, 20, 30)
    assert box_at(a, b, 0) == a
    m = box_at(a, b, 0.5)
    assert (m.cx, m.cy, m.w, m.h) == pytest.approx((5, 10, 15, 20))
    e = box_at(a, b, 1)
    assert (e.cx, e.w) == pytest.approx((10, 20))


def gradient(w, h):
    im = Image.new("RGB", (w, h))
    im.putdata([(x * 255 // (w - 1), y * 255 // (h - 1), 7) for y in range(h) for x in range(w)])
    return im


def test_affine_data():
    assert affine_for(Box(50, 40, 100, 80), 100, 80) == (1.0, 0, 0.0, 0, 1.0, 0.0)
    assert affine_for(Box(50, 40, 50, 40), 100, 80) == (0.5, 0, 25.0, 0, 0.5, 20.0)


def test_identity_box_reproduces_source():
    src = gradient(64, 48)
    out = frame_image(src, Box(32, 24, 64, 48), 64, 48)
    assert out.size == (64, 48) and out.mode == "RGB"
    assert out.tobytes() == src.tobytes()


def test_half_box_samples_centre_region():
    src = gradient(64, 48)
    out = frame_image(src, Box(32, 24, 32, 24), 64, 48)
    # output centre maps to the source centre; left edge to x ~ 16, so red ~ 255*16/63
    r_left = out.getpixel((0, 24))[0]
    r_right = out.getpixel((63, 24))[0]
    assert abs(r_left - 255 * 16.25 / 63) < 6
    assert abs(r_right - 255 * 47.75 / 63) < 6
    assert abs(out.getpixel((32, 24))[0] - 128) < 6


def test_progress():
    assert progress(0.0, 1.0, 3.0, 0.5) < 0  # before the visible span... clamped below
    assert progress(0.75, 1.0, 3.0, 0.5) == pytest.approx(0.0)
    assert progress(3.25, 1.0, 3.0, 0.5) == pytest.approx(1.0)
    assert progress(2.0, 1.0, 3.0, 0.5) == pytest.approx(0.5)
    assert progress(2.0, 1.0, 3.0, 0.0) == pytest.approx(0.5)


def test_crossfade_alpha():
    assert crossfade_alpha(0.0, 5.0, 1.0) == 0
    assert crossfade_alpha(4.5, 5.0, 1.0) == 0
    assert crossfade_alpha(5.0, 5.0, 1.0) == pytest.approx(0.5)
    assert crossfade_alpha(5.5, 5.0, 1.0) == 1
    assert crossfade_alpha(9.0, 5.0, 1.0) == 1
    assert crossfade_alpha(4.99, 5.0, 0) == 0
    assert crossfade_alpha(5.0, 5.0, 0) == 1
    assert math.isclose(crossfade_alpha(5.25, 5.0, 1.0), 0.75)
