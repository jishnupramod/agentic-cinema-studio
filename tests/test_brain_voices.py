from __future__ import annotations

import pytest

from filmkit.brain import BrainError
from filmkit.brain.runner import BrainCall
from filmkit.brain.voices import VOICES_SCHEMA, VOICES_SYSTEM, ClaudeVoiceDrafter, FakeVoiceDrafter
from filmkit.models import Character


# --- stub runner -------------------------------------------------------------------


class StubRunner:
    """Records every `ask` call and replays canned replies from a queue, in order.
    A queued `BrainError` is raised instead of returned."""

    def __init__(self) -> None:
        self.queue: list[dict | BrainError] = []
        self.requests: list[tuple[str, dict, str, BrainCall]] = []

    def queue_ask(self, response: dict | BrainError) -> None:
        self.queue.append(response)

    def ask(self, prompt: str, schema: dict, system: str, call: BrainCall) -> dict:
        self.requests.append((prompt, schema, system, call))
        response = self.queue.pop(0)
        if isinstance(response, BrainError):
            raise response
        return response


# --- fixtures ------------------------------------------------------------------------

MIRA = Character(name="Mira", description="a lighthouse keeper's daughter", tokens="mira tokens")
TOM = Character(name="Tom", description="a fisherman", tokens="tom tokens")
SILENT = Character(name="Silent", description="never speaks", tokens="silent tokens")


def _characters() -> dict[str, Character]:
    return {"mira": MIRA, "tom": TOM, "silent": SILENT}


def _lines() -> dict[str, list[str]]:
    return {
        "mira": ["It will reach the sea.", "I have watched it for years."],
        "tom": ["The tide is turning."],
    }


def _reply(*items: tuple[str, str]) -> dict:
    return {"voices": [{"id": cid, "description": desc} for cid, desc in items]}


# --- exact text ------------------------------------------------------------------------


def test_voices_system_exact_text():
    expected = (
        "You describe how film characters sound, for a voice designer. For each character write "
        "one or two plain sentences covering gender, age, pitch, accent, pace, texture and manner "
        "of speaking, based on the character description and their lines. Begin with the fixed "
        "attributes in these exact words: male or female; child, teenager, adult or elderly; for "
        "adults only and only when it matters, low pitch or high pitch; and the accent as one "
        "nationality word followed by \"accent\" (for example \"indian accent\", \"british accent\", "
        "\"american accent\"). Then describe pace, texture and manner. Never mention appearance, "
        "clothing or the plot. Reply only through the structured output."
    )
    assert VOICES_SYSTEM == expected


# --- schema ------------------------------------------------------------------------


def test_voices_schema_structure_and_required():
    assert VOICES_SCHEMA["type"] == "object"
    assert VOICES_SCHEMA["additionalProperties"] is False
    assert VOICES_SCHEMA["required"] == ["voices"]

    item = VOICES_SCHEMA["properties"]["voices"]["items"]
    assert item["type"] == "object"
    assert item["additionalProperties"] is False
    assert set(item["required"]) == {"id", "description"}
    assert item["properties"]["id"]["type"] == "string"
    assert item["properties"]["description"]["type"] == "string"


# --- ClaudeVoiceDrafter.draft --------------------------------------------------------


def test_draft_calls_runner_once_with_voices_schema_and_system_and_call():
    runner = StubRunner()
    runner.queue_ask(_reply(("mira", "a warm, young woman"), ("tom", "a gruff older man")))
    drafter = ClaudeVoiceDrafter(runner)

    result = drafter.draft(_characters(), _lines())

    assert len(runner.requests) == 1
    prompt, schema, system, call = runner.requests[0]
    assert schema is VOICES_SCHEMA
    assert system is VOICES_SYSTEM
    assert call == BrainCall("voices", "-", "-")
    assert result == {"mira": "a warm, young woman", "tom": "a gruff older man"}


def test_draft_prompt_lists_each_speaking_character_with_description_and_tokens():
    runner = StubRunner()
    runner.queue_ask(_reply(("mira", "d1"), ("tom", "d2")))
    drafter = ClaudeVoiceDrafter(runner)

    drafter.draft(_characters(), _lines())

    prompt = runner.requests[0][0]
    assert '- mira "Mira": a lighthouse keeper\'s daughter; tokens: mira tokens' in prompt
    assert '- tom "Tom": a fisherman; tokens: tom tokens' in prompt


def test_draft_prompt_lists_each_characters_lines():
    runner = StubRunner()
    runner.queue_ask(_reply(("mira", "d1"), ("tom", "d2")))
    drafter = ClaudeVoiceDrafter(runner)

    drafter.draft(_characters(), _lines())

    prompt = runner.requests[0][0]
    assert '  - "It will reach the sea."' in prompt
    assert '  - "I have watched it for years."' in prompt
    assert '  - "The tide is turning."' in prompt


def test_draft_prompt_caps_lines_at_eight_per_character():
    runner = StubRunner()
    runner.queue_ask(_reply(("mira", "d1")))
    drafter = ClaudeVoiceDrafter(runner)

    ten_lines = [f"line {i}" for i in range(10)]
    drafter.draft({"mira": MIRA}, {"mira": ten_lines})

    prompt = runner.requests[0][0]
    for i in range(8):
        assert f'  - "line {i}"' in prompt
    assert '  - "line 8"' not in prompt
    assert '  - "line 9"' not in prompt


def test_draft_omits_a_character_with_no_lines_from_the_prompt_and_sends_no_call_when_none_speak():
    runner = StubRunner()
    runner.queue_ask(_reply(("mira", "d1")))
    drafter = ClaudeVoiceDrafter(runner)

    drafter.draft(_characters(), _lines())

    prompt = runner.requests[0][0]
    assert "silent" not in prompt
    assert "Silent" not in prompt


def test_draft_sends_no_call_when_no_character_has_lines():
    runner = StubRunner()
    drafter = ClaudeVoiceDrafter(runner)

    result = drafter.draft(_characters(), {})

    assert runner.requests == []
    assert result == {}


def test_draft_drops_unknown_ids_from_the_reply():
    runner = StubRunner()
    runner.queue_ask(_reply(("mira", "d1"), ("ghost", "d2")))
    drafter = ClaudeVoiceDrafter(runner)

    result = drafter.draft(_characters(), _lines())

    assert result == {"mira": "d1"}


def test_draft_drops_blank_descriptions():
    runner = StubRunner()
    runner.queue_ask(_reply(("mira", "  "), ("tom", "d2")))
    drafter = ClaudeVoiceDrafter(runner)

    result = drafter.draft(_characters(), _lines())

    assert result == {"tom": "d2"}


def test_draft_brain_error_propagates():
    runner = StubRunner()
    runner.queue_ask(BrainError("usage_limit", "out of quota"))
    drafter = ClaudeVoiceDrafter(runner)

    with pytest.raises(BrainError) as exc_info:
        drafter.draft(_characters(), _lines())
    assert exc_info.value.kind == "usage_limit"


# --- FakeVoiceDrafter ----------------------------------------------------------------


def test_fake_voice_drafter_returns_natural_adult_voice_per_speaking_character():
    drafter = FakeVoiceDrafter()

    result = drafter.draft(_characters(), _lines())

    assert result == {
        "mira": "Mira, natural adult voice",
        "tom": "Tom, natural adult voice",
    }


def test_fake_voice_drafter_skips_characters_with_no_lines():
    drafter = FakeVoiceDrafter()

    result = drafter.draft(_characters(), _lines())

    assert "silent" not in result
