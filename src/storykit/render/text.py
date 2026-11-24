from __future__ import annotations

from functools import lru_cache
from importlib.resources import files
from typing import Literal

from PIL import ImageFont

from ..models import CardTheme

_OPSZ = {"sans": (14, 32), "serif": (8, 60), "display": (1, 1000)}  # Oswald has no opsz axis


@lru_cache(maxsize=256)
def _load(path: str, px: int, weight: int, opsz: int) -> ImageFont.FreeTypeFont:
    font = ImageFont.truetype(path, px)
    values = []
    for ax in font.get_variation_axes():
        name = ax["name"]
        name = name.decode() if isinstance(name, bytes) else name
        want = weight if "weight" in name.lower() else opsz
        values.append(min(ax["maximum"], max(ax["minimum"], want)))  # axis order differs per font
    font.set_variation_by_axes(values)
    return font


def load_font(family: Literal["serif", "sans", "display"], px: int, weight: int, theme: CardTheme) -> ImageFont.FreeTypeFont:
    """Cached; the returned font must not be mutated (it carries its variation state)."""
    name = {"serif": theme.font_serif, "sans": theme.font_sans, "display": theme.font_display}[family]
    path = files("storykit") / "fonts" / f"{name}.ttf"
    lo, hi = _OPSZ[family]
    return _load(str(path), px, weight, min(hi, max(lo, px)))


def wrap(text: str, font, max_w: int) -> list[str]:
    lines: list[str] = []
    cur = ""
    for word in text.split():
        while font.getlength(word) > max_w:  # split an over-long word
            if cur:
                lines.append(cur)
                cur = ""
            n = len(word)
            while n > 1 and font.getlength(word[:n]) > max_w:
                n -= 1
            lines.append(word[:n])
            word = word[n:]
        trial = f"{cur} {word}" if cur else word
        if cur and font.getlength(trial) > max_w:
            lines.append(cur)
            cur = word
        else:
            cur = trial
    if cur:
        lines.append(cur)
    return lines
