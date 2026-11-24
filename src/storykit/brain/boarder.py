"""ClaudeBoarder: one headless `claude` call per chapter that proposes how to group numbered script
units into image and card beats. Its reply has no authority: `storykit.board.validate_draft` checks
every rule and `assemble` builds the storyboard. FakeBoarder is the deterministic, no-LLM stand-in."""

from __future__ import annotations

from typing import Protocol

from filmkit.brain.runner import BrainCall, ClaudeRunner

from ..board import MOVES, PACE_WORDS
from ..models import Beat, CastEntry, Story
from ..script import Unit



class Boarder(Protocol):
    name: str

    def draft(self, chunk: list[Unit], cast: dict[str, CastEntry], story: Story,
              problems: list[str] | None, previous: list[Beat] | None = None) -> dict: ...


BOARD_SYSTEM = (
    "You are a storyboard artist for a narrated still-image video. You receive numbered script units "
    "and group them into beats: each image beat is one picture shown while its units are spoken; each "
    "card beat is a title, chapter or key-term card. Use one image per 1-3 sentences, with one clear, "
    "drawable moment per image. For each image beat write a picture: describe what is seen, never text "
    "to be written in the image unless the story is about that text. Reuse the known cast ids for the "
    "characters and places that appear; add a cast stub for any recurring place or character that is "
    "missing (add a place for any recurring setting). Send a cast stub with a visual description (looks, "
    "age, clothing; for a place its look and period) for every speaking character and every recurring "
    "place, even when its id is already known but listed as \"(no description yet)\" -- that stub fills "
    "in the missing description. Write pictures and descriptions literally, as what an illustrator would "
    "draw: no metaphors or \"X-style\" comparisons (the image model draws them literally -- a "
    "\"chandelier-style refrigerator\" became a ceiling chandelier). Choose camera moves that suit the "
    "composition.\n\n"
    "Rules, all checked by code:\n"
    "- Every unit listed (except overlays) appears in exactly one beat, in script order; overlays are "
    "never listed, they attach to their beat automatically.\n"
    "- A title, chapter or term unit is the first unit of its own beat, and that beat has kind card. A "
    "beat holds at most one card unit. A title beat has no speech units; a chapter or term beat has at "
    "most 2 speech units.\n"
    "- An image beat has only speech units, at least one. Its spoken words stay within the pace limit "
    "unless it holds exactly one unit. Its picture is not blank. Its move is one of: "
    + ", ".join(MOVES) + ". Its cast has at most 3 ids, each a known cast id or a stub you add, "
    "of kind character or place (never the narrator or a voice).\n"
    "- A beat that follows an overlay must be an image beat, and a beat holds at most one overlay.\n"
    "- Stub ids match [a-z][a-z0-9_]* and are never 'narrator'.\n"
    "For a card beat send picture \"\", cast [] and move \"still\". Reply only through the structured output."
)

_BEAT_SCHEMA: dict = {
    "type": "object",
    "additionalProperties": False,
    "required": ["units", "kind", "picture", "cast", "move"],
    "properties": {
        "units": {"type": "array", "items": {"type": "string"}},
        "kind": {"type": "string", "enum": ["image", "card"]},
        "picture": {"type": "string"},
        "cast": {"type": "array", "items": {"type": "string"}},
        "move": {"type": "string", "enum": list(MOVES)},
    },
}

_STUB_SCHEMA: dict = {
    "type": "object",
    "additionalProperties": False,
    "required": ["id", "kind", "name", "description"],
    "properties": {
        "id": {"type": "string"},
        "kind": {"type": "string", "enum": ["character", "place"]},
        "name": {"type": "string"},
        "description": {"type": "string"},
    },
}

BOARD_SCHEMA: dict = {
    "type": "object",
    "additionalProperties": False,
    "required": ["beats", "cast"],
    "properties": {
        "beats": {"type": "array", "items": _BEAT_SCHEMA},
        "cast": {"type": "array", "items": _STUB_SCHEMA},
    },
}


def _unit_line(u: Unit) -> str:
    if u.kind == "speech":
        return f"{u.id} [speech {u.speaker}] {u.text}"
    if u.kind == "term":
        return f"{u.id} [term] {u.heading}: {u.text}"
    return f"{u.id} [{u.kind}] {u.text}"


PREVIOUS_NOTE = (
    "The script was edited. This is how the previous version of this chapter was storyboarded. Keep the grouping, "
    "picture (copy its text exactly), cast and move of every beat whose narration is unchanged or only reworded; "
    "make new beats only for new material; leave out beats whose narration is gone.")


def _previous_line(b: Beat) -> str:
    said = " / ".join(f"{ln.speaker.upper()}: {ln.text}" for ln in b.lines) or "-"
    if b.kind == "card" and b.card is not None:
        return f"- card ({b.card.type}) {b.card.title or b.card.heading} | narration: {said}"
    parts = [f"- image | narration: {said}"]
    if b.overlay:
        parts.append(f"overlay: {b.overlay}")
    parts += [f"picture: {b.picture}", f"cast: {', '.join(b.cast) or '-'}", f"move: {b.move}"]
    return " | ".join(parts)


def _prompt(chunk: list[Unit], cast: dict[str, CastEntry], story: Story, problems: list[str] | None,
            previous: list[Beat] | None = None) -> str:
    parts = [
        f"Story title: {story.title}",
        f"Style: {story.style or '(none given)'}",
        f"Aspect: {story.aspect}",
        f"Pace: {story.pace} (an image beat with more than one unit holds at most {PACE_WORDS[story.pace]} spoken words)",
    ]
    known = [f"- {cid} ({e.kind}) {e.name}: "
             + (e.description.strip() or ("(no description yet)" if e.kind != "voice" else ""))
             for cid, e in cast.items()]
    parts.append("Known cast:\n" + ("\n".join(known) if known else "(none)"))
    parts.append("Units:\n" + "\n".join(_unit_line(u) for u in chunk))
    if previous is not None:
        parts.append(PREVIOUS_NOTE + "\n" + ("\n".join(_previous_line(b) for b in previous) or "(no beats)"))
    if problems:
        parts.append("YOUR PREVIOUS DRAFT HAD THESE PROBLEMS:\n" + "\n".join(f"- {p}" for p in problems))
    return "\n\n".join(parts)


class ClaudeBoarder:
    name = "claude"

    def __init__(self, runner: ClaudeRunner) -> None:
        self.runner = runner

    def draft(self, chunk: list[Unit], cast: dict[str, CastEntry], story: Story,
              problems: list[str] | None, previous: list[Beat] | None = None) -> dict:
        call = BrainCall("board", chunk[0].id, "-")
        return self.runner.ask(_prompt(chunk, cast, story, problems, previous), BOARD_SCHEMA, BOARD_SYSTEM, call)


_FAKE_MOVES = ("push_in", "pan_right", "pull_out", "pan_left")


class FakeBoarder:
    """Deterministic, no LLM: card units get their own beat, speech is packed greedily up to the
    pace limit (a new beat also starts wherever an overlay precedes a unit)."""

    name = "fake"

    def __init__(self) -> None:
        self._n = 0
        self.calls = 0
        self.previous: list[list[Beat] | None] = []

    def draft(self, chunk: list[Unit], cast: dict[str, CastEntry], story: Story,
              problems: list[str] | None, previous: list[Beat] | None = None) -> dict:
        self.calls += 1
        self.previous.append(previous)
        limit = PACE_WORDS[story.pace]
        beats: list[dict] = []
        cur: list[Unit] = []

        def flush() -> None:
            if not cur:
                return
            speakers: list[str] = []
            for u in cur:
                if u.speaker in cast and cast[u.speaker].kind == "character" and u.speaker not in speakers:
                    speakers.append(u.speaker)
            beats.append({"units": [u.id for u in cur], "kind": "image",
                          "picture": cur[0].text[:80],
                          "cast": speakers[:3], "move": _FAKE_MOVES[self._n % len(_FAKE_MOVES)]})
            self._n += 1
            cur.clear()

        after_overlay = False
        for u in chunk:
            if u.kind == "overlay":
                after_overlay = True
                continue
            if u.kind != "speech":
                flush()
                beats.append({"units": [u.id], "kind": "card", "picture": "", "cast": [], "move": "still"})
            else:
                if after_overlay or (cur and sum(x.words for x in cur) + u.words > limit):
                    flush()
                cur.append(u)
            after_overlay = False
        flush()
        return {"beats": beats, "cast": []}
