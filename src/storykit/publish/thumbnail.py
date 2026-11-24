"""The kit's bold-hook thumbnails: the picture near full brightness, a dark fade on the text side, and a 2–5 word hook
in the story's display font with the last line in its accent colour. Pillow only; the same inputs give the same bytes."""
from __future__ import annotations

import io

from PIL import Image, ImageDraw, ImageEnhance

from ..models import CardTheme
from ..render.cards import _cover
from ..render.text import load_font

THUMB_SIZE = (1280, 720)
COVER_SIZE = (1080, 1920)
UPSCALE_OVER = 1.5
MAX_BYTES = 2_000_000
BRIGHTNESS = 0.92
FADE_ALPHA = 0.82


class HookTooLong(ValueError):
    pass


class TooBig(ValueError):
    pass


def size_of(shape: str) -> tuple[int, int]:
    return THUMB_SIZE if shape == "thumbnail" else COVER_SIZE


def enlargement(picture_size: tuple[int, int], target: tuple[int, int]) -> float:
    """How much covering `target` enlarges the picture (above 1 means upscaling)."""
    return max(target[0] / picture_size[0], target[1] / picture_size[1])


def _rgb(hex_colour: str) -> tuple[int, int, int]:
    return tuple(int(hex_colour[i:i + 2], 16) for i in (1, 3, 5))


def _fade(size: tuple[int, int], portrait: bool, side: str, colour: tuple[int, int, int]) -> Image.Image:
    w, h = size
    mask = Image.new("L", size, 0)
    d = ImageDraw.Draw(mask)
    span = round((0.55 if portrait else 0.62) * (h if portrait else w))
    for i in range(span):
        a = round(255 * FADE_ALPHA * (1 - i / span))
        if portrait:
            d.line([(0, h - 1 - i), (w, h - 1 - i)], fill=a)
        elif side == "left":
            d.line([(i, 0), (i, h)], fill=a)
        else:
            d.line([(w - 1 - i, 0), (w - 1 - i, h)], fill=a)
    layer = Image.new("RGBA", size, colour + (0,))
    layer.putalpha(mask)
    return layer


def _wrap(words: list[str], font, max_w: float) -> list[str]:
    lines, cur = [], ""
    for word in words:
        trial = f"{cur} {word}".strip()
        if cur and font.getlength(trial) > max_w:
            lines.append(cur)
            cur = word
        else:
            cur = trial
    lines.append(cur)
    return lines


def _fit(hook: str, theme: CardTheme, box_w: float, start_px: int, floor_px: int):
    words = hook.upper().split()
    px = start_px
    while px >= floor_px:
        font = load_font("display", px, 700, theme)
        lines = _wrap(words, font, box_w)
        if len(lines) <= 3 and all(font.getlength(line) <= box_w for line in lines):
            return font, lines
        px = int(px * 0.94)
    raise HookTooLong(f"the hook \"{hook}\" doesn't fit even at the smallest size — shorten it")


def draw_thumbnail(picture: Image.Image, size: tuple[int, int], hook: str, side: str, theme: CardTheme) -> Image.Image:
    w, h = size
    portrait = h > w
    base = ImageEnhance.Brightness(_cover(picture.convert("RGB"), size)).enhance(BRIGHTNESS).convert("RGBA")
    base.alpha_composite(_fade(size, portrait, side, _rgb(theme.paper)))
    box_w = (0.86 if portrait else 0.55) * w
    font, lines = _fit(hook, theme, box_w, round((0.16 if portrait else 0.20) * h), round((0.05 if portrait else 0.06) * h))
    step = round(font.size * 1.02)
    total = step * len(lines)
    y = round(0.88 * h - total) if portrait else round((h - total) / 2)
    shadow = max(2, round(0.006 * h))
    text = Image.new("RGBA", size, (0, 0, 0, 0))
    d = ImageDraw.Draw(text)
    margin = round(0.05 * w)
    for i, line in enumerate(lines):
        lw = font.getlength(line)
        x = round((w - lw) / 2) if portrait else (margin if side == "left" else round(w - margin - lw))
        colour = _rgb(theme.accent if i == len(lines) - 1 else theme.ink)
        d.text((x + shadow, y + shadow), line, font=font, fill=(0, 0, 0, 178))
        d.text((x, y), line, font=font, fill=colour + (255,))
        y += step
    base.alpha_composite(text)
    return base.convert("RGB")


def jpeg_bytes(img: Image.Image) -> bytes:
    """JPEG at quality 92, stepping down by 6 (to 60) until it is within YouTube's 2 MB."""
    for quality in range(92, 59, -6):
        buf = io.BytesIO()
        img.convert("RGB").save(buf, "JPEG", quality=quality, optimize=True)
        if buf.tell() <= MAX_BYTES:
            return buf.getvalue()
    raise TooBig("the image is over 2 MB even at JPEG quality 60")
