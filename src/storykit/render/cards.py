from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Literal

from PIL import Image, ImageChops, ImageColor, ImageDraw, ImageEnhance, ImageFilter

from ..models import Beat, CardTheme
from .text import load_font, wrap


SETTLED_S = 0.9
_START_SCALE = {"punch": 1.25, "pop": 0.6, "fade": 1.0, "rise": 1.0}
_RISE = 0.25  # of the layer's height


@dataclass(frozen=True)
class Anim:
    kind: Literal["punch", "pop", "fade", "rise"]
    start: float
    length: float


@dataclass
class Layer:
    image: Image.Image  # RGBA
    x: int  # settled top-left
    y: int
    anim: Anim
    px: int = 0  # font size used (0 for non-text layers)


def _ease_out(u: float) -> float:
    u = min(1.0, max(0.0, u))
    return 1.0 - (1.0 - u) ** 3


def layer_state(anim: Anim, t: float) -> tuple[float, float, float]:
    """(alpha, scale, downward offset as a fraction of the layer's height) at card-local time t."""
    u = 1.0 if anim.length <= 0 else _ease_out((t - anim.start) / anim.length)
    if t < anim.start:
        u = 0.0
    s0 = _START_SCALE[anim.kind]
    scale = s0 + (1.0 - s0) * u
    dy = _RISE * (1.0 - u) if anim.kind == "rise" else 0.0
    return float(u), float(scale), float(dy)


def compose(base: Image.Image, layers: list[Layer], t: float) -> Image.Image:
    out = base.copy()
    for lay in layers:
        alpha, scale, dy = layer_state(lay.anim, t)
        if alpha <= 0.0:
            continue
        img = lay.image
        if scale != 1.0:
            img = img.resize((max(1, round(img.width * scale)), max(1, round(img.height * scale))),
                             Image.Resampling.BICUBIC)
        if alpha < 1.0:
            a = img.getchannel("A").point(lambda v: round(v * alpha))
            img = img.copy()
            img.putalpha(a)
        cx = lay.x + lay.image.width / 2
        cy = lay.y + lay.image.height / 2 + dy * lay.image.height
        out.paste(img.convert("RGB"), (round(cx - img.width / 2), round(cy - img.height / 2)), img.getchannel("A"))
    return out


@lru_cache(maxsize=8)
def _vignette_mask(size: tuple[int, int]) -> Image.Image:
    n = 64
    small = Image.new("L", (n, n))
    small.putdata([round(255 * (0.30 + 0.52 * min(1.0, ((x - (n - 1) / 2) ** 2 + (y - (n - 1) / 2) ** 2) ** 0.5
                                                   / ((n - 1) / 2 * 2 ** 0.5)) ** 1.6))
                   for y in range(n) for x in range(n)])
    return small.resize(size, Image.Resampling.BICUBIC)


def apply_vignette(img: Image.Image) -> Image.Image:
    out = img.copy()
    out.paste((0, 0, 0), (0, 0, *img.size), _vignette_mask(img.size))
    return out


DIM = 0.60  # picture brightness behind card text


def dim_and_vignette(img: Image.Image) -> Image.Image:
    """Dim a card picture to DIM brightness, then apply the vignette (stills and video share this)."""
    return apply_vignette(ImageEnhance.Brightness(img.convert("RGB")).enhance(DIM))


def _u(size: tuple[int, int]) -> int:
    return min(size)


def _cover(img: Image.Image, size: tuple[int, int]) -> Image.Image:
    w, h = size
    s = max(w / img.width, h / img.height)
    nw, nh = max(w, round(img.width * s)), max(h, round(img.height * s))
    img = img.convert("RGB").resize((nw, nh), Image.Resampling.LANCZOS)
    left, top = (nw - w) // 2, (nh - h) // 2
    return img.crop((left, top, left + w, top + h))


def _ellipsize(text: str, font, max_w: int) -> str:
    """Cut `text` so that it plus an ellipsis fits in max_w."""
    if font.getlength(text) <= max_w:
        return text
    while text and font.getlength(text.rstrip() + "…") > max_w:
        text = text[:-1]
    return text.rstrip() + "…"


def _fit(text: str, family: str, weight: int, px: int, max_w: int, max_lines: int, theme: CardTheme, floor: int):
    """Shrink px by 5 % steps until the wrapped text fits max_lines; at the floor, ellipsize the last line."""
    px = max(px, floor)
    while True:
        font = load_font(family, px, weight, theme)
        lines = wrap(text, font, max_w)
        broken = any(font.getlength(word) > max_w for word in text.split())  # prefer smaller over a mid-word break
        if len(lines) <= max_lines and not broken:
            return font, lines, px
        if px <= floor:
            lines = lines[:max_lines - 1] + [_ellipsize(" ".join(lines[max_lines - 1:]), font, max_w)]
            return font, lines, px
        px = max(floor, round(px * 0.95) if round(px * 0.95) < px else px - 1)


def _text_layer(lines, font, fill, step, *, align: Literal["center", "left"], shadow: bool):
    """RGBA image of the lines (with a soft drop shadow when asked) and the padding used."""
    px = font.size
    pad = round((0.15 if shadow else 0.04) * px)
    asc, desc = font.getmetrics()
    widths = [font.getlength(l) for l in lines]
    iw = round(max(widths)) + 2 * pad
    ih = (len(lines) - 1) * step + asc + desc + 2 * pad

    def mask(dy: int) -> Image.Image:
        m = Image.new("L", (iw, ih), 0)
        d = ImageDraw.Draw(m)
        for i, (line, lw) in enumerate(zip(lines, widths)):
            x = pad + ((iw - 2 * pad - lw) / 2 if align == "center" else 0)
            d.text((x, pad + i * step + dy), line, font=font, fill=255)
        return m

    img = Image.new("RGBA", (iw, ih), (0, 0, 0, 0))
    if shadow:
        sm = mask(round(0.04 * px)).filter(ImageFilter.GaussianBlur(0.06 * px)).point(lambda v: round(v * 0.6))
        img.paste((0, 0, 0, 255), (0, 0), sm)
    ink = Image.new("RGBA", (iw, ih), ImageColor.getrgb(fill) + (255,))
    ink_mask = mask(0)
    ink.putalpha(ink_mask)
    out = Image.alpha_composite(img, ink)
    top, bottom = ink_mask.getbbox()[1], ink_mask.getbbox()[3]  # trim the font's empty line-box space
    return out.crop((0, max(0, top - pad), iw, min(ih, bottom + pad))), pad


def _pill(text: str, font, fill, text_fill, tracking: float = 0.0) -> Image.Image:
    px = font.size
    asc, desc = font.getmetrics()
    chars = list(text) if tracking else [text]
    adv = [font.getlength(c) + (tracking * px if i < len(chars) - 1 else 0) for i, c in enumerate(chars)]
    padx, pady = round(0.65 * px), round(0.4 * px)
    w, h = round(sum(adv)) + 2 * padx, asc + desc + 2 * pady
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((0, 0, w - 1, h - 1), radius=h / 2, fill=ImageColor.getrgb(fill) + (255,))
    x = float(padx)
    for c, a in zip(chars, adv):
        d.text((x, pady), c, font=font, fill=ImageColor.getrgb(text_fill) + (255,))
        x += a
    return img


def _outline(text: str, font, colour, stroke: int) -> Image.Image:
    px = font.size
    pad = stroke + 2 + round(0.2 * px)  # room for the blurred shadow
    asc, desc = font.getmetrics()
    size = (round(font.getlength(text)) + 2 * pad, asc + desc + 2 * pad)
    outer, inner = Image.new("L", size, 0), Image.new("L", size, 0)
    ImageDraw.Draw(outer).text((pad, pad), text, font=font, fill=255, stroke_width=stroke, stroke_fill=255)
    ImageDraw.Draw(inner).text((pad, pad), text, font=font, fill=255)
    ring = ImageChops.subtract(outer, inner)
    img = Image.new("RGBA", size, ImageColor.getrgb(colour) + (255,))
    img.putalpha(ring)
    sm = ring.filter(ImageFilter.GaussianBlur(0.06 * px)).point(lambda v: round(v * 0.6))
    shadow = Image.new("RGBA", size, (0, 0, 0, 0))
    shadow.paste((0, 0, 0, 255), (0, round(0.04 * px)), sm)
    img = Image.alpha_composite(shadow, img)
    l, t, r, b = img.getchannel("A").getbbox()
    return img.crop((max(0, l), max(0, t), min(size[0], r), min(size[1], b)))


def _ink_rows(img: Image.Image) -> tuple[int, int]:
    """Top and bottom rows of a layer's visible ink (alpha > 200), ignoring the soft shadow's faint tail."""
    box = img.getchannel("A").point(lambda v: 255 if v > 200 else 0).getbbox()
    return (box[1], box[3]) if box else (0, img.height)


def _luminance(colour: str) -> float:
    r, g, b = ImageColor.getrgb(colour)[:3]
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _text_colour(theme: CardTheme, on_picture: bool) -> str:
    """Ink on paper; over a (dimmed, vignetted) picture, the lighter of ink and paper."""
    if not on_picture:
        return theme.ink
    return max(theme.ink, theme.paper, key=_luminance)


def _stack(size, parts, *, left: int | None) -> list[Layer]:
    """parts: [(image, gap_above, anim, px)] stacked top to bottom; centred, or left-aligned at `left`."""
    w, h = size
    total = sum(img.height + gap for img, gap, _, _ in parts)
    y = round((h - total) / 2)
    layers = []
    for img, gap, anim, px in parts:
        y += gap
        x = round((w - img.width) / 2) if left is None else left
        layers.append(Layer(img, x, y, anim, px))
        y += img.height
    return layers


def _fits(parts, h) -> bool:
    return sum(img.height + gap for img, gap, _, _ in parts) <= 0.86 * h


def build_title(size, theme: CardTheme, title: str, subtitle: str, *, on_picture: bool = False) -> list[Layer]:
    w, h = size
    u = _u(size)
    portrait = h > w
    floor = max(12, round(0.02 * u))
    k = 1.0
    while True:
        px0 = round((0.21 * w if portrait else 0.14 * u) * k)
        pad0 = round(0.15 * px0)
        font, lines, px = _fit(title.upper(), "display", 700, px0, int(0.86 * w) - 2 * pad0, 3, theme, floor)
        img, _ = _text_layer(lines, font, _text_colour(theme, on_picture), round(0.95 * px), align="center",
                             shadow=True)
        parts = [(img, 0, Anim("punch", 0.0, 0.45), px)]
        if subtitle.strip():
            spx0 = round((0.05 * w if portrait else 0.036 * u) * k)
            sfont, slines, spx = _fit(subtitle, "sans", 600, spx0, int(0.86 * w) - round(1.3 * spx0), 1, theme, floor)
            parts.append((_pill(slines[0], sfont, theme.accent, theme.paper), round(0.03 * u),
                          Anim("fade", 0.35, 0.45), spx))
        if _fits(parts, h) or px <= floor:
            return _stack(size, parts, left=None)
        k *= 0.9


def build_chapter(size, theme: CardTheme, name: str, number: int | None, *,
                  on_picture: bool = False) -> list[Layer]:
    w, h = size
    u = _u(size)
    portrait = h > w
    floor = max(12, round(0.02 * u))
    k = 1.0
    npx = 0
    while True:
        parts = []
        if number is not None:
            npx = round((0.44 * w if portrait else 0.30 * u) * k)
            nfont = load_font("display", npx, 700, theme)
            parts.append((_outline(f"{number:02d}", nfont, theme.accent, max(3, round(0.012 * u))), 0,
                          Anim("pop", 0.0, 0.35), npx))
        px0 = round((0.15 * w if portrait else 0.11 * u) * k)
        pad0 = round(0.15 * px0)
        font, lines, px = _fit(name.upper(), "display", 700, px0, int(0.86 * w) - 2 * pad0, 3, theme, floor)
        img, _ = _text_layer(lines, font, _text_colour(theme, on_picture), round(0.95 * px), align="center",
                             shadow=True)
        gap = 0
        if number is not None:  # 0.02·u from the number's visible stroke to the name's ink (shadow tails may overlap)
            num = parts[0][0]
            gap = round(0.02 * u) - (num.height - _ink_rows(num)[1]) - _ink_rows(img)[0]
        parts.append((img, gap, Anim("punch", 0.15, 0.45), px))
        if _fits(parts, h) or (px <= floor and number is None):
            return _stack(size, parts, left=None)
        if px <= floor and npx <= floor:
            return _stack(size, parts, left=None)
        k *= 0.9


def build_term(size, theme: CardTheme, heading: str, body: str) -> list[Layer]:
    w, h = size
    u = _u(size)
    portrait = h > w
    floor = max(12, round(0.02 * u))
    left = round(0.08 * w)
    k = 1.0
    while True:
        ppx0 = round((0.044 * w if portrait else 0.032 * u) * k)
        pfont = load_font("sans", ppx0, 600, theme)
        pill = _pill("KEY TERM", pfont, theme.accent, theme.paper, tracking=0.15)
        parts = [(pill, 0, Anim("fade", 0.0, 0.40), ppx0)]
        hpx0 = round((0.17 * w if portrait else 0.13 * u) * k)
        hfont, hlines, hpx = _fit(heading.upper(), "display", 700, hpx0,
                                  int(0.84 * w) - 2 * round(0.04 * hpx0), 3, theme, floor)
        himg, _ = _text_layer(hlines, hfont, theme.ink, round(0.95 * hpx), align="left", shadow=False)
        parts.append((himg, round(0.05 * u), Anim("punch", 0.10, 0.45), hpx))
        bpx = 0
        if body.strip():
            bpx0 = round((0.062 * w if portrait else 0.044 * u) * k)
            bfont, blines, bpx = _fit(body, "sans", 500, bpx0, int((0.84 if portrait else 0.70) * w) - 2 * round(0.04 * bpx0),
                                      8 if portrait else 6, theme, floor)
            bimg, _ = _text_layer(blines, bfont, theme.ink, round(1.4 * bpx), align="left", shadow=False)
            parts.append((bimg, round(0.045 * u), Anim("rise", 0.40, 0.45), bpx))
        if _fits(parts, h) or (hpx <= floor and (not bpx or bpx <= floor)):
            layers = _stack(size, parts, left=left)
            for lay in layers:  # line the visible left edges up: trim each layer's empty left columns
                l0 = lay.image.getchannel("A").getbbox()[0]
                lay.image = lay.image.crop((l0, 0, lay.image.width, lay.image.height))
            return layers
        k *= 0.9


@dataclass(frozen=True)
class CardInfo:
    number: int | None
    picture: Path | None


def card_info(beats: list[tuple[Beat, Path | None]]) -> dict[int, CardInfo]:
    """Chapter numbers and background pictures for the card beats, keyed by list index."""
    def next_picture(start: int) -> Path | None:
        for b, img in beats[start:]:
            if b.kind == "card" and b.card.type == "chapter":
                return None
            if b.kind == "image" and img is not None:
                return img
        return None

    out: dict[int, CardInfo] = {}
    first = next((img for b, img in beats if b.kind == "image" and img is not None), None)
    n = 0
    for i, (b, _) in enumerate(beats):
        if b.kind != "card":
            continue
        if b.card.type == "title":
            out[i] = CardInfo(None, first)
        elif b.card.type == "chapter":
            n += 1
            out[i] = CardInfo(n, next_picture(i + 1))
        else:
            out[i] = CardInfo(None, None)
    return out


def card_background(size, theme: CardTheme, picture: Image.Image | None) -> Image.Image:
    if picture is None:
        return Image.new("RGB", size, theme.paper)
    return dim_and_vignette(_cover(picture, size))


def draw_title(size, theme: CardTheme, title: str, subtitle: str, background: Image.Image | None) -> Image.Image:
    layers = build_title(size, theme, title, subtitle, on_picture=background is not None)
    return compose(card_background(size, theme, background), layers, SETTLED_S + 1.0)


def draw_chapter(size, theme: CardTheme, name: str, number: int | None = None,
                 background: Image.Image | None = None) -> Image.Image:
    layers = build_chapter(size, theme, name, number, on_picture=background is not None)
    return compose(card_background(size, theme, background), layers, SETTLED_S + 1.0)


def draw_term(size, theme: CardTheme, heading: str, body: str) -> Image.Image:
    return compose(card_background(size, theme, None), build_term(size, theme, heading, body), SETTLED_S + 1.0)


def draw_box_text(frame: Image.Image, lines: list[str], font, theme: CardTheme, *, pad: int, step: int,
                  left: int | None, bottom: int, alpha: float, radius: int) -> tuple[int, int, int, int]:
    """A paper-coloured 'opacity' box with ink text, composited into `frame` in place.
    left=None centres the box horizontally and centres each row; else the box starts at `left`."""
    widths = [font.getlength(l) for l in lines]
    bw, bh = round(max(widths) + 2 * pad), len(lines) * step + 2 * pad
    x0 = (frame.width - bw) // 2 if left is None else left
    y0 = bottom - bh
    box = (x0, y0, x0 + bw, y0 + bh)
    region = frame.crop(box)
    band = Image.new("L", (bw, bh), 0)
    ImageDraw.Draw(band).rounded_rectangle((0, 0, bw - 1, bh - 1), radius=radius, fill=round(255 * alpha))
    region.paste(Image.new("RGB", (bw, bh), theme.paper), (0, 0), band)
    mask = Image.new("L", (bw, bh), 0)
    md = ImageDraw.Draw(mask)
    for i, (line, lw) in enumerate(zip(lines, widths)):
        lx = pad + ((bw - 2 * pad - lw) / 2 if left is None else 0)
        md.text((lx, pad + i * step + (step - font.size) / 2), line, font=font, fill=255)
    if alpha < 1 and left is not None:  # overlay text fades with the band; captions are fixed
        mask = mask.point(lambda v: round(v * alpha / 0.7))
    region.paste(Image.new("RGB", (bw, bh), theme.ink), (0, 0), mask)
    frame.paste(region, box[:2])
    return box


def draw_overlay(frame: Image.Image, theme: CardTheme, text: str, alpha: float) -> tuple[int, int, int, int] | None:
    """Top-left date/place band (clear of the bottom captions); returns its box, None when alpha <= 0.
    Text too wide for the frame (less a margin on each side) is set smaller, down to 60 % of the
    normal size, then wrapped onto at most two rows."""
    if alpha <= 0:
        return None
    w, h = frame.size
    u = min(w, h)
    normal = round(u * 0.04)
    left, pad = round(u * 0.06), round(u * 0.02)
    room = w - 2 * left - 2 * pad
    px, floor = normal, max(1, round(normal * 0.6))
    font = load_font("sans", px, 600, theme)
    while font.getlength(text) > room and px > floor:
        px -= 1
        font = load_font("sans", px, 600, theme)
    rows = [text]
    if font.getlength(text) > room:
        rows = wrap(text, font, room)
        if len(rows) > 2:
            rows = [rows[0], _ellipsize(" ".join(rows[1:]), font, room)]
    step = round(px * 1.25)
    top = round(h * (0.12 if h > w else 0.08))
    return draw_box_text(frame, rows, font, theme, pad=pad, step=step, left=left,
                  bottom=top + len(rows) * step + 2 * pad, alpha=0.7 * min(1.0, alpha), radius=round(u * 0.01))
