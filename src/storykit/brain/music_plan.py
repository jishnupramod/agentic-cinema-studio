"""MusicPlanner: one headless `claude` call that proposes a music cue (tags, bpm, key) per chapter.
Its reply is checked against the chapter list; FakeMusicPlanner is the deterministic, no-LLM stand-in."""

from __future__ import annotations

from typing import Protocol

from filmkit.brain import BrainError
from filmkit.brain.runner import BrainCall, ClaudeRunner

from ..models import Story
from ..music.plan import KEYS, CueSpan, MusicCue, MusicPlan, load_plan, missing_spans, plan_path, save_plan
from ..project import StoryProject
from ..timeline import build_timeline

OPENING_WORDS = 60

MUSIC_PLAN_SCHEMA: dict = {
    "type": "object",
    "additionalProperties": False,
    "required": ["cues"],
    "properties": {"cues": {"type": "array", "items": {
        "type": "object",
        "additionalProperties": False,
        "required": ["id", "tags", "bpm", "key"],
        "properties": {
            "id": {"type": "string"},
            "tags": {"type": "string"},
            "bpm": {"type": "integer"},
            "key": {"type": "string", "enum": list(KEYS)},
        },
    }}},
}

MUSIC_PLAN_SYSTEM = (
    "You score narrated illustrated stories with instrumental background music. You receive the chapters "
    "of one story; write exactly one music cue per listed chapter, using the chapter's id. For each cue, "
    "tags is a compact comma-separated description an AI music model understands: genre, instruments, "
    "mood, energy and tempo feel. Never ask for vocals, lyrics or artist names. Choose a bpm and a key "
    "that suit the mood. Neighbouring cues should feel like one score (related keys and instrumentation) "
    "while following each chapter's mood. Keep the energy low enough to sit under narration. "
    "The music must play continuously from start to end: ask for sustained, flowing textures (pads, held "
    "chords, a steady pulse) and avoid words that invite long rests or silence, such as sparse, minimal, "
    "pauses, breaks or silence. "
    "Reply only through the structured output."
)


class MusicPlanner(Protocol):
    name: str

    def plan(self, story: Story, chapters: list[tuple[str, str, str]]) -> MusicPlan: ...


def chapter_texts(project: StoryProject, spans: list[CueSpan]) -> list[tuple[str, str, str]]:
    """(cue id, chapter title, opening text of at most 60 words) per span, from the storyboard lines."""
    board = project.storyboard()
    tl = build_timeline(project, allow_missing=True)
    starts = {pb.beat.id: pb.start for pb in tl.beats}
    out = []
    for span in spans:
        words: list[str] = []
        for beat in board.beats if board else []:
            start = starts.get(beat.id)
            if start is None or not (span.start - 1e-6 <= start < span.end - 1e-6):
                continue
            for line in beat.lines:
                words += line.text.split()
            if len(words) >= OPENING_WORDS:
                break
        out.append((span.id, span.chapter or project.story.title, " ".join(words[:OPENING_WORDS])))
    return out


def _prompt(story: Story, chapters: list[tuple[str, str, str]]) -> str:
    parts = [f"Story title: {story.title}", f"Style: {story.style or '(none given)'}",
             f"Aspect: {story.aspect} ({'a vertical short' if story.aspect == '9:16' else 'long-form'})", "Chapters:"]
    for cid, title, text in chapters:
        parts.append(f"{cid} | {title} | {text}")
    return "\n".join(parts)


class ClaudeMusicPlanner:
    name = "claude"

    def __init__(self, runner: ClaudeRunner) -> None:
        self.runner = runner

    def plan(self, story: Story, chapters: list[tuple[str, str, str]]) -> MusicPlan:
        call = BrainCall("music_plan", "-", "-")
        reply = self.runner.ask(_prompt(story, chapters), MUSIC_PLAN_SCHEMA, MUSIC_PLAN_SYSTEM, call)
        titles = {cid: title for cid, title, _ in chapters}
        got = {c["id"]: c for c in reply.get("cues", []) if isinstance(c, dict) and c.get("id") in titles}
        missing = [cid for cid in titles if cid not in got]
        if missing:
            raise BrainError("invalid_reply", f"the music plan has no cue for: {', '.join(missing)}")
        try:
            return MusicPlan(cues=[MusicCue(id=cid, chapter=titles[cid], tags=got[cid]["tags"],
                                            bpm=got[cid]["bpm"], key=got[cid]["key"]) for cid in titles])
        except (ValueError, KeyError, TypeError) as e:
            raise BrainError("invalid_reply", f"the music plan is invalid: {e}") from e


class FakeMusicPlanner:
    name = "fake"

    def plan(self, story: Story, chapters: list[tuple[str, str, str]]) -> MusicPlan:
        return MusicPlan(cues=[MusicCue(id=cid, chapter=title, tags="calm documentary underscore, soft piano and strings",
                                        bpm=80, key="D minor") for cid, title, _ in chapters])


def plan_missing(project: StoryProject, planner: MusicPlanner, spans: list[CueSpan]) -> list[str]:
    """Cues for chapters without one (new chapters after a re-storyboard); the other cues are kept. Saves the plan
    and returns the ids it added — refused when music.yaml changed meanwhile (a cue edited during the brain call)."""
    path = plan_path(project)
    before = path.read_bytes() if path.is_file() else b""
    plan = load_plan(project)
    if plan is None:
        return []
    missing = missing_spans(plan, spans)
    if not missing:
        return []
    wanted = {s.id for s in missing}
    drafted = planner.plan(project.story, chapter_texts(project, missing))
    cues = {c.id: c for c in plan.cues} | {c.id: c for c in drafted.cues if c.id in wanted}
    save_plan(project, MusicPlan(cues=sorted(cues.values(), key=lambda c: int(c.id[1:]))), expect=before)
    return sorted(wanted, key=lambda i: int(i[1:]))
