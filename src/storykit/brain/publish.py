"""Publisher: one headless `claude` call that drafts a story's YouTube kit text — title (+ alternates), description,
tags, hashtags — and picks three pictures with a hook each. Its reply has no authority: `reply_to_plan` checks every
rule and the build computes timestamps and sources itself. FakePublisher is the deterministic, no-LLM stand-in."""
from __future__ import annotations

import re
from typing import Protocol

from filmkit.brain.runner import BrainCall, ClaudeRunner

from ..project import StoryError, StoryProject
from ..publish.model import DEFAULT_CREDITS, PublishPlan, ThumbPick, plan_problems
from ..publish.text import parse_sources
from ..script import script_hash
from ..timeline import PlacedBeat, Timeline, build_timeline

NARRATION_WORDS = 3000
CANDIDATES = 24
_SENTENCE_END = re.compile(r"(?<=[.!?…])\s+")

PUBLISH_SCHEMA: dict = {
    "type": "object",
    "additionalProperties": False,
    "required": ["title", "alternates", "description", "tags", "hashtags", "thumbnails"],
    "properties": {
        "title": {"type": "string"},
        "alternates": {"type": "array", "items": {"type": "string"}},
        "description": {"type": "string"},
        "tags": {"type": "array", "items": {"type": "string"}},
        "hashtags": {"type": "array", "items": {"type": "string"}},
        "thumbnails": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["beat", "hook", "side"],
            "properties": {"beat": {"type": "string"}, "hook": {"type": "string"},
                           "side": {"type": "string", "enum": ["left", "right"]}}}},
    },
}

PUBLISH_SYSTEM = (
    "You prepare a narrated illustrated story for YouTube. You receive the story's title, format, length, chapters "
    "(with their opening lines), narration, sources and candidate pictures (beat id | what the picture shows | image "
    "file). Open the image files with the Read tool before choosing pictures.\n"
    "Write: a title (at most 100 characters, the main keyword early, accurate to the story, never all capitals, no < "
    "or >), two alternate titles in other directions, a description that opens with a hook working within its first "
    "150 characters and then summarises the story in a few sentences (no chapter list, no links, no hashtags — those "
    "are added for you), 10-20 tags mixing broad and specific searches, and up to 3 hashtags (letters and digits "
    "only, no #).\n"
    "Pick as many different pictures for thumbnails as the brief asks (three when the story has enough): striking at "
    "a small size, with a clear subject. For each write a hook of 2-5 words (at most 28 characters) — the hooks take "
    "different angles (intrigue, stakes, one striking moment) — and give `side`: the side of the picture with room "
    "for text (left or right), away from faces and the subject.\n"
    "Everything must be true to the narration; never promise what the story doesn't show. Write in the story's "
    "language. Reply only through the structured output."
)


class Publisher(Protocol):
    name: str

    def draft(self, brief: str, problems: list[str] | None) -> dict: ...


def candidates(timeline: Timeline, limit: int = CANDIDATES) -> list[PlacedBeat]:
    """Up to `limit` image beats with a chosen picture, spread evenly over the story."""
    pool = [pb for pb in timeline.beats if pb.beat.kind == "image" and pb.image is not None]
    if len(pool) <= limit:
        return pool
    return [pool[round(i * (len(pool) - 1) / (limit - 1))] for i in range(limit)] if limit > 1 else pool[:1]


def _is_chapter(pb: PlacedBeat) -> bool:
    return pb.beat.kind == "card" and pb.beat.card is not None and pb.beat.card.type == "chapter"


def _opening(timeline: Timeline, i: int) -> str:
    """The first sentence narrated from chapter card i on (its own line, else a later beat's, before the next
    chapter); empty when the chapter has no narration."""
    for j, pb in enumerate(timeline.beats[i:], i):
        if j > i and _is_chapter(pb):
            break
        for line in pb.lines:
            if line.text.strip():
                return _SENTENCE_END.split(line.text.strip(), maxsplit=1)[0]
    return ""


def thumbnail_count(timeline: Timeline) -> int:
    """How many thumbnails the brain picks: three, or one per picture when the story has fewer."""
    return min(3, len(candidates(timeline)))


def publish_brief(project: StoryProject, timeline: Timeline) -> str:
    story = project.story
    first = timeline.beats[0].beat.card if timeline.beats and timeline.beats[0].beat.card else None
    parts = [f"Story title: {first.title if first and first.title else story.title}",
             f"Subtitle: {first.subtitle if first and first.subtitle else '-'}",
             f"Language: {story.voice_language()}",
             f"Format: {'vertical short (9:16)' if story.aspect == '9:16' else 'long-form (16:9)'}",
             f"Length: {timeline.total / 60:.1f} minutes"]
    chapters = []
    for i, pb in enumerate(timeline.beats):
        if _is_chapter(pb):
            opening = _opening(timeline, i)
            chapters.append(f"- {pb.beat.card.title}" + (f" — opens: {opening}" if opening else ""))
    parts.append("Chapters:\n" + ("\n".join(chapters) if chapters else "(none)"))
    words: list[str] = []
    for pb in timeline.beats:
        for line in pb.lines:
            words += line.text.split()
    parts.append("Narration:\n" + " ".join(words[:NARRATION_WORDS]))
    sources = parse_sources(project.sources_path)
    if sources:
        parts.append("Sources:\n" + "\n".join(f"- {t}" for t, _ in sources))
    parts.append("Candidate pictures:\n" + "\n".join(
        f"{pb.beat.id} | {pb.beat.picture} | {pb.image.relative_to(project.root)}" for pb in candidates(timeline)))
    count = thumbnail_count(timeline)
    parts.append(f"Thumbnails: pick {count} different pictures from the candidates." if count > 1
                 else "Thumbnails: pick 1 picture from the candidates.")
    return "\n\n".join(parts)


def _dedupe(tags: list[str]) -> list[str]:
    seen, out = set(), []
    for t in (t.strip() for t in tags):
        if t and t.lower() not in seen:
            seen.add(t.lower())
            out.append(t)
    return out


def reply_to_plan(raw, project: StoryProject, timeline: Timeline) -> tuple[PublishPlan | None, list[str]]:
    if not isinstance(raw, dict):
        return None, ["the reply must be an object"]
    pictured = {pb.beat.id for pb in timeline.beats if pb.beat.kind == "image" and pb.image is not None}
    problems = [f"thumbnail picture {t.get('beat')!r} is not an image beat with a chosen picture"
                for t in raw.get("thumbnails", []) if isinstance(t, dict) and t.get("beat") not in pictured]
    try:
        plan = PublishPlan(
            title=str(raw.get("title", "")).strip(), alternates=[str(a).strip() for a in raw.get("alternates", [])],
            description=str(raw.get("description", "")).strip(), tags=_dedupe([str(t) for t in raw.get("tags", [])]),
            hashtags=[str(h).strip().lstrip("#") for h in raw.get("hashtags", [])], credits=DEFAULT_CREDITS,
            drafted_from=script_hash(project.script_path.read_text(encoding="utf-8")),
            thumbnails=[ThumbPick(beat=t["beat"], hook=str(t["hook"]).strip(), side=t.get("side", "left"))
                        for t in raw.get("thumbnails", []) if isinstance(t, dict) and t.get("beat") in pictured])
    except (ValueError, KeyError, TypeError) as e:
        return None, problems + [f"the reply is malformed: {e}"]
    problems += [f"{field}: {msg}" for field, msg in plan_problems(plan).items()]
    want = thumbnail_count(timeline)
    if len(plan.thumbnails) != want:
        problems.append(f"give exactly {want} thumbnail{'s' if want != 1 else ''}, each a different picture")
    return (None if problems else plan), problems


def draft_publish(project: StoryProject, publisher: Publisher) -> PublishPlan:
    timeline = build_timeline(project)
    if not any(pb.beat.kind == "image" and pb.image is not None for pb in timeline.beats):
        raise StoryError("the story has no pictures to make a thumbnail from")
    brief = publish_brief(project, timeline)
    problems: list[str] | None = None
    for _attempt in range(2):
        plan, problems = reply_to_plan(publisher.draft(brief, problems), project, timeline)
        if plan is not None:
            return plan
    raise StoryError("the brain's publish draft broke these rules:\n" + "\n".join(f"- {p}" for p in problems))


class ClaudePublisher:
    name = "claude"

    def __init__(self, runner: ClaudeRunner) -> None:
        self.runner = runner

    def draft(self, brief: str, problems: list[str] | None) -> dict:
        prompt = brief if not problems else brief + "\n\nYOUR PREVIOUS DRAFT HAD THESE PROBLEMS:\n" + \
            "\n".join(f"- {p}" for p in problems)
        return self.runner.ask(prompt, PUBLISH_SCHEMA, PUBLISH_SYSTEM, BrainCall("publish", "-", "-"),
                               tools=("Read",))


_BEAT_LINE = re.compile(r"^(b\d{3,}) \| ", re.M)


class FakePublisher:
    """Deterministic, no LLM: the story title, a plain description and the first three candidate pictures."""

    name = "fake"

    def __init__(self) -> None:
        self.calls = 0
        self.briefs: list[str] = []

    def draft(self, brief: str, problems: list[str] | None) -> dict:
        self.calls += 1
        self.briefs.append(brief)
        title = next((line.split(": ", 1)[1] for line in brief.splitlines() if line.startswith("Story title: ")),
                     "A story")
        beats = _BEAT_LINE.findall(brief)[:3]
        hooks = ["The first picture", "What came next", "How it ended"]
        return {"title": title[:100], "alternates": [f"{title} — the story"[:100], f"{title} explained"[:100]],
                "description": f"The story of {title}.", "tags": [title.lower(), "history", "story"],
                "hashtags": ["Story"], "thumbnails": [{"beat": b, "hook": h, "side": "left"}
                                                      for b, h in zip(beats, hooks)]}
