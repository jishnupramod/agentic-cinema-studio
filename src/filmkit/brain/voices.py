"""ClaudeVoiceDrafter: one headless `claude` call that drafts a plain-words voice
description per character, from the bible entry and the character's own lines. The
filmmaker edits the result; VoiceStudio turns it into a designed voice later
(`filmkit.audio.voices.audition`, via `/design/describe`).

Its output has no authority beyond the free-text `description` field it writes into
`VoiceSpec`: `filmkit.audio.voices.draft_voices` is the only thing that turns a draft
into a file, and it never overwrites an existing `voice.yaml`.
"""

from __future__ import annotations

from ..models import Character
from .runner import BrainCall, ClaudeRunner

_MAX_LINES = 8

VOICES_SYSTEM = (
    "You describe how film characters sound, for a voice designer. For each character write "
    "one or two plain sentences covering gender, age, pitch, accent, pace, texture and manner "
    "of speaking, based on the character description and their lines. Begin with the fixed "
    "attributes in these exact words: male or female; child, teenager, adult or elderly; for "
    "adults only and only when it matters, low pitch or high pitch; and the accent as one "
    "nationality word followed by \"accent\" (for example \"indian accent\", \"british accent\", "
    "\"american accent\"). Then describe pace, texture and manner. Never mention appearance, "
    "clothing or the plot. Reply only through the structured output."
)

_VOICE_ITEM_SCHEMA: dict = {
    "type": "object",
    "additionalProperties": False,
    "required": ["id", "description"],
    "properties": {
        "id": {"type": "string"},
        "description": {"type": "string"},
    },
}

VOICES_SCHEMA: dict = {
    "type": "object",
    "additionalProperties": False,
    "required": ["voices"],
    "properties": {
        "voices": {"type": "array", "items": _VOICE_ITEM_SCHEMA},
    },
}


def _character_section(cid: str, character: Character, lines: list[str]) -> str:
    rows = [f'- {cid} "{character.name}": {character.description}; tokens: {character.tokens}']
    rows.extend(f'  - "{line}"' for line in lines[:_MAX_LINES])
    return "\n".join(rows)


def _prompt(speaking: dict[str, Character], lines: dict[str, list[str]]) -> str:
    return "\n\n".join(_character_section(cid, character, lines[cid]) for cid, character in speaking.items())


class ClaudeVoiceDrafter:
    """A voice drafter backed by a `ClaudeRunner` (a headless `claude` CLI call)."""

    name = "claude"

    def __init__(self, runner: ClaudeRunner) -> None:
        self.runner = runner

    def draft(self, characters: dict[str, Character], lines: dict[str, list[str]]) -> dict[str, str]:
        """One `runner.ask` call drafting a description for every character with at least one
        line. A character with no lines is not sent and gets no draft. Unknown ids and blank
        descriptions in the reply are dropped. Raises whatever `BrainError` the runner raises."""
        speaking = {cid: character for cid, character in characters.items() if lines.get(cid)}
        if not speaking:
            return {}

        prompt = _prompt(speaking, lines)
        call = BrainCall("voices", "-", "-")
        raw = self.runner.ask(prompt, VOICES_SCHEMA, VOICES_SYSTEM, call)

        drafts: dict[str, str] = {}
        for item in raw.get("voices", []):
            cid = item.get("id")
            description = (item.get("description") or "").strip()
            if cid not in speaking or not description:
                continue
            drafts[cid] = description
        return drafts


class FakeVoiceDrafter:
    """A voice drafter that never calls an LLM. The CLI's `--fake-brain` / dry-run path is
    its only caller."""

    name = "fake"

    def draft(self, characters: dict[str, Character], lines: dict[str, list[str]]) -> dict[str, str]:
        return {
            cid: f"{character.name}, natural adult voice"
            for cid, character in characters.items()
            if lines.get(cid)
        }
