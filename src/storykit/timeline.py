from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .models import Beat, Card, ImageTake, LineTake, TimingConfig
from .project import StoryError, StoryProject


@dataclass(frozen=True)
class PlacedLine:
    n: int
    start: float
    duration: float
    file: Path | None
    text: str


@dataclass(frozen=True)
class PlacedBeat:
    beat: Beat
    start: float
    end: float
    lines: list[PlacedLine]
    image: Path | None

    @property
    def duration(self) -> float:
        return self.end - self.start


@dataclass(frozen=True)
class Timeline:
    beats: list[PlacedBeat]
    total: float


def reading_time(card: Card) -> float:
    words = len(f"{card.heading} {card.body}".split())
    return max(3.0, words / 3 + 1.5)


def voiced_length(durations: list[float], t: TimingConfig) -> float:
    return t.lead_s + sum(durations) + t.gap_s * (len(durations) - 1) + t.tail_s


def beat_length(beat: Beat, durations: list[float], t: TimingConfig) -> float:
    if beat.kind == "image":
        if durations:
            return max(t.min_beat_s, voiced_length(durations, t))
        return beat.hold if beat.hold is not None else t.min_beat_s
    card = beat.card
    if card.type == "title":
        return t.title_s
    base = t.chapter_s if card.type == "chapter" else reading_time(card)
    return max(base, voiced_length(durations, t)) if durations else base


def _picked_line(project: StoryProject, beat: Beat, n: int) -> tuple[LineTake | None, Path | None]:
    take_id = beat.lines[n - 1].take
    if not take_id:
        return None, None
    folder = project.line_dir(beat.id, n)
    rec = next((r for r in project.records(folder, LineTake) if r.take_id == take_id), None)
    if rec is None or rec.outcome != "ok" or not rec.file or rec.duration is None:
        return None, None
    return rec, folder / rec.file


def _picked_image(project: StoryProject, beat: Beat) -> Path | None:
    if not beat.image:
        return None
    folder = project.beat_images_dir(beat.id)
    rec = next((r for r in project.records(folder, ImageTake) if r.take_id == beat.image), None)
    if rec is None or rec.outcome != "ok" or not rec.file:
        return None
    return folder / rec.file


def build_timeline(project: StoryProject, *, allow_missing: bool = False) -> Timeline:
    board = project.storyboard()
    if board is None:
        raise StoryError("no storyboard — run acs story board")
    t = project.story.timing
    missing: list[str] = []
    staged = []  # (beat, [(n, duration, file, text)], image)
    for beat in board.beats:
        lines = []
        for n, line in enumerate(beat.lines, start=1):
            rec, file = _picked_line(project, beat, n)
            if rec is None:
                missing.append(f"{beat.id} line {n}: no picked take")
                lines.append((n, len(line.text.split()) / 2.5, None, line.text))
            else:
                lines.append((n, rec.duration, file, line.text))
        image = None
        if beat.kind == "image":
            image = _picked_image(project, beat)
            if image is None:
                missing.append(f"{beat.id}: no picked image")
        staged.append((beat, lines, image))
    if missing and not allow_missing:
        raise StoryError("; ".join(missing))

    placed: list[PlacedBeat] = []
    cursor = 0.0
    for beat, lines, image in staged:
        durations = [d for _, d, _, _ in lines]
        end = cursor + beat_length(beat, durations, t)
        at = cursor + t.lead_s
        out = []
        for n, d, file, text in lines:
            out.append(PlacedLine(n=n, start=at, duration=d, file=file, text=text))
            at += d + t.gap_s
        placed.append(PlacedBeat(beat=beat, start=cursor, end=end, lines=out, image=image))
        cursor = end
    return Timeline(beats=placed, total=cursor)
