from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ..models import Character, Shot
    from ..project import Project

_LEADING_PAREN_RE = re.compile(r"^\(([^)]*)\)\s*")
_PAREN_RE = re.compile(r"\([^)]*\)")
_WHITESPACE_RE = re.compile(r"\s+")
_KEY_SEP_RE = re.compile(r"[ _-]+")


@dataclass(frozen=True)
class DialogueLine:
    speaker_label: str
    speaker_id: str
    text: str
    delivery: str | None


class LineProblem(Exception):
    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


def _key(s: str) -> str:
    return _KEY_SEP_RE.sub("_", s.strip().casefold())


def parse_dialogue(raw: str) -> tuple[str, str, str | None]:
    """Split a `Shot.dialogue` line ("SPEAKER: line") into (speaker_label, spoken_text,
    delivery). A parenthetical at the very start of the text becomes the delivery hint;
    every other parenthetical is stripped from the text. Raises LineProblem when there is
    no colon, an empty label, or empty text."""
    if ":" not in raw:
        raise LineProblem(f"dialogue line has no speaker: {raw!r}")
    label, _, rest = raw.partition(":")
    label = label.strip()
    rest = rest.strip()
    if not label:
        raise LineProblem(f"dialogue line has an empty speaker label: {raw!r}")
    if not rest:
        raise LineProblem(f"speaker '{label}' has no dialogue text")

    delivery: str | None = None
    m = _LEADING_PAREN_RE.match(rest)
    if m:
        delivery = m.group(1).strip()
        rest = rest[m.end():]

    text = _PAREN_RE.sub(" ", rest)
    text = _WHITESPACE_RE.sub(" ", text).strip()
    if not text:
        raise LineProblem(f"speaker '{label}' has no dialogue text")

    return label, text, delivery


def resolve_speaker(label: str, characters: dict[str, "Character"], on_shot: list[str]) -> str:
    """Resolve a dialogue speaker label to a character id, comparing a normalised key
    (casefold, runs of spaces/underscores/hyphens collapsed to "_") of the label against
    each character's id and name. Raises LineProblem when no character matches, or when
    the matching character is not in `on_shot`."""
    target = _key(label)
    for cid, character in characters.items():
        if _key(cid) == target or _key(character.name) == target:
            if cid not in on_shot:
                raise LineProblem(f"speaker '{label}' is not in this shot's characters")
            return cid
    raise LineProblem(f"speaker '{label}' is not a character")


def shot_line(project: "Project", shot: "Shot") -> DialogueLine | None:
    """Parse and resolve `shot.dialogue`. Returns None when the shot has no dialogue.
    Raises LineProblem on a malformed line or an unresolvable speaker."""
    if not shot.dialogue:
        return None
    label, text, delivery = parse_dialogue(shot.dialogue)
    speaker_id = resolve_speaker(label, project.characters, shot.characters)
    return DialogueLine(speaker_label=label, speaker_id=speaker_id, text=text, delivery=delivery)
