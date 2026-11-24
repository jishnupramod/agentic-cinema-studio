from __future__ import annotations

from dataclasses import dataclass

from PIL import Image

from ..models import CardTheme
from ..timeline import Timeline
from .cards import draw_box_text
from .text import load_font

LIMITS = {"16:9": (42, 2), "9:16": (24, 3)}


@dataclass(frozen=True)
class Cue:
    start: float
    end: float
    text: str


def split_cues(text: str, start: float, duration: float, max_chars: int, max_rows: int) -> list[Cue]:
    rows: list[str] = []
    for word in text.split():
        if rows and len(rows[-1]) + 1 + len(word) <= max_chars:
            rows[-1] += " " + word
        else:
            rows.append(word)
    groups = [rows[i:i + max_rows] for i in range(0, len(rows), max_rows)]
    weights = [sum(len(r.replace(" ", "")) for r in g) for g in groups]
    total = sum(weights)
    cues, done = [], 0
    for i, (g, wt) in enumerate(zip(groups, weights)):
        a = start + duration * done / total
        done += wt
        b = start + duration if i == len(groups) - 1 else start + duration * done / total
        cues.append(Cue(a, b, "\n".join(g)))
    return cues


def timeline_cues(timeline: Timeline, aspect: str, *, include_cards: bool = False) -> list[Cue]:
    """Cues for every spoken line of the image beats; include_cards adds the lines spoken over cards
    (captions.srt carries all narration; burned-in captions stay off the cards)."""
    max_chars, max_rows = LIMITS[aspect]
    out: list[Cue] = []
    for pb in timeline.beats:
        if pb.beat.kind != "image" and not include_cards:
            continue
        for line in pb.lines:
            out += split_cues(line.text, line.start, line.duration, max_chars, max_rows)
    return out


def _stamp(t: float) -> str:
    ms = round(t * 1000)
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def to_srt(cues: list[Cue]) -> str:
    return "".join(f"{i}\n{_stamp(c.start)} --> {_stamp(c.end)}\n{c.text}\n\n" for i, c in enumerate(cues, 1))


def draw_caption(frame: Image.Image, text: str, theme: CardTheme, aspect: str) -> tuple[int, int, int, int]:
    w, h = frame.size
    u = min(w, h)
    px = round(u * (0.045 if aspect == "16:9" else 0.055))
    font = load_font("sans", px, 600, theme)
    return draw_box_text(frame, text.split("\n"), font, theme, pad=round(u * 0.02), step=round(px * 1.25), left=None,
                  bottom=round(h * (0.92 if aspect == "16:9" else 0.78)), alpha=0.75, radius=round(u * 0.012))
