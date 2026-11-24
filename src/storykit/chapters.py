"""Chapters of a script and of a storyboard reduced to content fingerprints, and the pairing of a new script's
chapters with an old storyboard's — the first step of re-storyboarding with carry-over. Unlike drafting's
`board.chunk_units`, the opening before the first chapter heading (the title and any first lines) is a chapter of its
own here, so a moved first chapter is still recognised."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from .models import Beat, Storyboard
from .script import Unit

Item = tuple[str, ...]
How = Literal["reused", "paired", "new"]


def norm(text: str) -> str:
    """Whitespace collapsed: the form every fingerprint compares."""
    return " ".join(text.split())


@dataclass(frozen=True)
class Fingerprint:
    items: tuple[Item, ...]        # cards and speech in order, consecutive same-speaker speech merged
    overlays: tuple[str, ...]      # date/place captions in order (a beat records its overlay, not its sentence)


def _speech(items: list[Item], speaker: str, text: str) -> None:
    text = norm(text)
    if not text:
        return
    if items and items[-1][0] == "speech" and items[-1][1] == speaker:
        items[-1] = ("speech", speaker, f"{items[-1][2]} {text}")
    else:
        items.append(("speech", speaker, text))


def units_fingerprint(units: list[Unit]) -> Fingerprint:
    items: list[Item] = []
    overlays: list[str] = []
    for u in units:
        if u.kind == "overlay":
            overlays.append(norm(u.text))
        elif u.kind == "speech":
            _speech(items, u.speaker, u.text)
        elif u.kind == "title":
            items.append(("title", norm(u.text), norm(u.subtitle)))
        elif u.kind == "chapter":
            items.append(("chapter", norm(u.text)))
        else:
            items.append(("term", norm(u.heading), norm(u.text)))
    return Fingerprint(tuple(items), tuple(overlays))


def beats_fingerprint(beats: list[Beat]) -> Fingerprint:
    items: list[Item] = []
    overlays: list[str] = []
    for b in beats:
        if b.overlay is not None:
            overlays.append(norm(b.overlay))
        card = b.card
        if card is not None:
            if card.type == "title":
                items.append(("title", norm(card.title), norm(card.subtitle)))
            elif card.type == "chapter":
                items.append(("chapter", norm(card.title)))
            else:
                items.append(("term", norm(card.heading), norm(card.body)))
        for line in b.lines:
            _speech(items, line.speaker, line.text)
    return Fingerprint(tuple(items), tuple(overlays))


def split_units(units: list[Unit]) -> list[list[Unit]]:
    """Every chapter heading starts a chapter; whatever comes before the first heading is one of its own; a
    script without headings is a single chapter."""
    out: list[list[Unit]] = []
    current: list[Unit] = []
    for u in units:
        if u.kind == "chapter" and current:
            out.append(current)
            current = []
        current.append(u)
    if current:
        out.append(current)
    return out


def board_chapters(board: Storyboard) -> list[list[Beat]]:
    """The storyboard's beats split the way `split_units` splits units (a chapter card always starts its beat)."""
    out: list[list[Beat]] = []
    current: list[Beat] = []
    for b in board.beats:
        if b.card is not None and b.card.type == "chapter" and current:
            out.append(current)
            current = []
        current.append(b)
    if current:
        out.append(current)
    return out


def music_cues(heads: list[bool]) -> list[str | None]:
    """The music cue each chapter plays under, given whether each starts with a chapter heading, as
    `music.plan.cue_spans` numbers cues: every heading starts the next cue; an opening before the first heading has
    no cue of its own (it plays under c01); without headings the one chapter is c01."""
    if not any(heads):
        return ["c01"] + [None] * (len(heads) - 1)
    out: list[str | None] = []
    k = 0
    for head in heads:
        k += head
        out.append(f"c{k:02d}" if head else None)
    return out


def units_title(units: list[Unit]) -> str:
    """The chapter's heading, or the story title for a first chunk without one: what title pairing compares."""
    for kind in ("chapter", "title"):
        u = next((u for u in units if u.kind == kind), None)
        if u is not None:
            return norm(u.text)
    return ""


def beats_title(beats: list[Beat]) -> str:
    for kind in ("chapter", "title"):
        b = next((b for b in beats if b.card is not None and b.card.type == kind), None)
        if b is not None:
            return norm(b.card.title)
    return ""


def units_chapter(units: list[Unit]) -> str:
    """The chapter heading as `music.plan.cue_spans` names a cue's chapter ("" when the chunk has none)."""
    return next((u.text for u in units if u.kind == "chapter"), "")


@dataclass(frozen=True)
class ChapterPair:
    new: int               # index of the new chapter
    old: int | None        # index of its previous version, if any
    how: How


@dataclass(frozen=True)
class Pairing:
    pairs: list[ChapterPair]     # one per new chapter, in new order
    removed: list[int]           # old chapters nobody paired with


def pair_chapters(new: list[Fingerprint], new_titles: list[str],
                  old: list[Fingerprint], old_titles: list[str]) -> Pairing:
    """Reused (same content at any position; each old chapter once; equal ones in order), then paired by title,
    then by position; the rest are new, and the old chapters nobody paired with are removed."""
    used: set[int] = set()
    found: list[ChapterPair | None] = [None] * len(new)

    def take(i: int, j: int, how: How) -> None:
        used.add(j)
        found[i] = ChapterPair(i, j, how)

    for i, fp in enumerate(new):
        j = next((j for j, o in enumerate(old) if j not in used and o == fp), None)
        if j is not None:
            take(i, j, "reused")
    for i, title in enumerate(new_titles):
        if found[i] is None and title:
            j = next((j for j, t in enumerate(old_titles) if j not in used and t == title), None)
            if j is not None:
                take(i, j, "paired")
    for i in range(len(new)):
        if found[i] is None and i < len(old) and i not in used:
            take(i, i, "paired")
    pairs = [p if p is not None else ChapterPair(i, None, "new") for i, p in enumerate(found)]
    return Pairing(pairs, [j for j in range(len(old)) if j not in used])
