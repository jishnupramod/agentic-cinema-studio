"""The kit's text: chapter timestamps from the render timeline (YouTube's rules applied), the sources from
sources.md, the assembled description and kit.md."""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from pathlib import Path

from ..timeline import Timeline
from .model import PublishPlan, tags_text

MIN_CHAPTERS = 3
MIN_CHAPTER_S = 10
_SOURCE = re.compile(r"^-\s.*\s—\s\[(?P<title>[^\]]+)\]\((?P<url>https?://(?:[^()\s]|\([^()\s]*\))+)\)\s*$")
CHECKLIST = [
    "Upload export/story.mp4 in YouTube Studio, and export/captions.srt under Subtitles.",
    "Paste export/publish/title.txt, description.txt and tags.txt.",
    "Upload export/publish/thumbnail-1.jpg — or all three under \"Test & compare\".",
    "Answer the altered or synthetic content question, \"made for kids\", and pick a category.",
]


def fmt_time(seconds: float) -> str:
    s = int(math.floor(seconds))
    h, rest = divmod(s, 3600)
    m, sec = divmod(rest, 60)
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"


@dataclass(frozen=True)
class Chapters:
    lines: list[str]
    why_not: str | None          # why YouTube wouldn't show chapters (then `lines` is empty)


def chapters(timeline: Timeline) -> Chapters:
    """The 0:00 mark is the intro (the title card) unless the story opens on a chapter card, or the first chapter
    comes within 10 s — then that chapter starts at 0:00 instead (YouTube drops every chapter for one too short)."""
    titles = [(pb.start, pb.beat.card.title) for pb in timeline.beats
              if pb.beat.kind == "card" and pb.beat.card is not None and pb.beat.card.type == "chapter"]
    if titles and math.floor(titles[0][0]) < MIN_CHAPTER_S:
        marks, intro = [(0.0, titles[0][1])] + titles[1:], False
    else:
        marks, intro = [(0.0, "Intro")] + titles, True
    if len(marks) < MIN_CHAPTERS:
        return Chapters([], f"YouTube needs at least {MIN_CHAPTERS} chapters; this story has {len(marks)}"
                            + (" (counting the intro)" if intro else ""))
    ends = [start for start, _ in marks[1:]] + [timeline.total]
    short = [title for (start, title), end in zip(marks, ends) if math.floor(end) - math.floor(start) < MIN_CHAPTER_S]
    if short:
        return Chapters([], f"YouTube needs every chapter to last at least {MIN_CHAPTER_S} seconds; too short: "
                            + ", ".join(short))
    return Chapters([f"{fmt_time(start)} {title}" for start, title in marks], None)


def parse_sources(path: Path) -> list[tuple[str, str]]:
    """(title, url) for each source bullet of sources.md, each url once, in first-seen order."""
    if not Path(path).is_file():
        return []
    seen: set[str] = set()
    out: list[tuple[str, str]] = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        m = _SOURCE.match(line.strip())
        if m and m["url"] not in seen:
            seen.add(m["url"])
            out.append((m["title"].strip(), m["url"]))
    return out


def assemble_description(plan: PublishPlan, chapters: Chapters, sources: list[tuple[str, str]]) -> str:
    parts = [plan.description.strip()] if plan.description.strip() else []
    if chapters.lines:
        parts.append("Chapters\n" + "\n".join(chapters.lines))
    if sources:
        parts.append("Sources\n" + "\n".join(f"{title} — {url}" for title, url in sources))
    if plan.credits.strip():
        parts.append(plan.credits.strip())
    if plan.hashtags:
        parts.append(" ".join(f"#{h}" for h in plan.hashtags))
    return "\n\n".join(parts) + "\n"


def kit_markdown(plan: PublishPlan, description: str, notes: list[str], images: list[str]) -> str:
    out = [f"# {plan.title}", ""]
    if plan.alternates:
        out += ["Other titles to try:", *[f"- {a}" for a in plan.alternates], ""]
    out += ["## Description", "", "```", description.rstrip("\n"), "```", "", "## Tags", "", tags_text(plan.tags), "",
            "## Thumbnails", "", *[f"- {name}" for name in images], ""]
    if notes:
        out += ["## Notes", "", *[f"- {n}" for n in notes], ""]
    out += ["## Upload checklist", "", *[f"- [ ] {c}" for c in CHECKLIST], ""]
    return "\n".join(out)
