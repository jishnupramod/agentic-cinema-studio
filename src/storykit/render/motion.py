from __future__ import annotations

import math
from dataclasses import dataclass

from PIL import Image

SCALE = {"push_in": (1.00, 1.12), "pull_out": (1.12, 1.00), "still": (1.04, 1.04)}
PAN_SCALE = 1.08
PAN_TRAVEL = 0.08


@dataclass(frozen=True)
class Box:
    cx: float
    cy: float
    w: float
    h: float


def ease(u: float) -> float:
    u = min(1.0, max(0.0, u))
    return 0.5 - 0.5 * math.cos(math.pi * u)


def base_box(src_w: int, src_h: int, out_w: int, out_h: int) -> Box:
    aspect = out_w / out_h
    if src_w / src_h > aspect:
        w, h = src_h * aspect, float(src_h)
    else:
        w, h = float(src_w), src_w / aspect
    return Box(src_w / 2, src_h / 2, w, h)


def _scaled(b: Box, s: float) -> Box:
    return Box(b.cx, b.cy, b.w / s, b.h / s)


def move_boxes(move: str, src_w: int, src_h: int, out_w: int, out_h: int) -> tuple[Box, Box]:
    base = base_box(src_w, src_h, out_w, out_h)
    if move in SCALE:
        s0, s1 = SCALE[move]
        return _scaled(base, s0), _scaled(base, s1)
    b = _scaled(base, PAN_SCALE)
    dx = dy = 0.0
    if move in ("pan_left", "pan_right"):
        dx = PAN_TRAVEL * src_w / 2
    else:
        dy = PAN_TRAVEL * src_h / 2
    sign = -1 if move in ("pan_left", "pan_up") else 1  # direction the centre travels

    def at(k: int) -> Box:  # k = -1 start side, +1 end side
        cx = min(max(b.cx + k * sign * dx, b.w / 2), src_w - b.w / 2)
        cy = min(max(b.cy + k * sign * dy, b.h / 2), src_h - b.h / 2)
        return Box(cx, cy, b.w, b.h)

    return at(-1), at(1)


def box_at(start: Box, end: Box, u: float) -> Box:
    e = ease(u)
    return Box(*(a + (b - a) * e for a, b in zip((start.cx, start.cy, start.w, start.h),
                                                   (end.cx, end.cy, end.w, end.h))))


def affine_for(box: Box, out_w: int, out_h: int) -> tuple[float, ...]:
    # Pillow evaluates the transform in continuous coordinates at output pixel centres, so a box
    # equal to the whole source at the same size is exactly the identity (pinned by a test).
    return (box.w / out_w, 0, box.cx - box.w / 2, 0, box.h / out_h, box.cy - box.h / 2)


def frame_image(src: Image.Image, box: Box, out_w: int, out_h: int) -> Image.Image:
    return src.transform((out_w, out_h), Image.Transform.AFFINE, affine_for(box, out_w, out_h),
                         resample=Image.Resampling.BICUBIC)


def progress(t: float, start: float, end: float, crossfade: float) -> float:
    a, b = start - crossfade / 2, end + crossfade / 2
    return (t - a) / (b - a)


def crossfade_alpha(t: float, boundary: float, crossfade: float) -> float:
    if crossfade <= 0:
        return 1.0 if t >= boundary else 0.0
    return min(1.0, max(0.0, (t - (boundary - crossfade / 2)) / crossfade))
