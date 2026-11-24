from storykit.board import PACE_WORDS, MOVES, chunk_units
from storykit.brain.boarder import BOARD_SCHEMA, BOARD_SYSTEM, ClaudeBoarder
from storykit.models import CastEntry, Story
from storykit.script import parse_script

SCRIPT = """# The Fall
_A siege_

## The Walls

[1452]

The fortress rose. It cut the strait.

> **Walls** Three layers of stone.

OLD TOM: We will not yield.
"""

CAST = {"old_tom": CastEntry(kind="character", name="Old Tom", description="grey beard"),
        "narrator": CastEntry(kind="voice", name="Narrator")}


class StubRunner:
    def __init__(self):
        self.calls = []
        self.stats = None

    def ask(self, prompt, schema, system, call):
        self.calls.append((prompt, schema, system, call))
        return {"beats": [], "cast": []}


def test_prompt_and_schema():
    r = StubRunner()
    chunk = chunk_units(parse_script(SCRIPT))[0]
    story = Story(title="The Fall", style="ink wash", aspect="9:16", pace="dense")
    out = ClaudeBoarder(r).draft(chunk, CAST, story, None)
    assert out == {"beats": [], "cast": []}
    prompt, schema, system, call = r.calls[0]
    assert schema is BOARD_SCHEMA and system == BOARD_SYSTEM
    assert (call.kind, call.shot_id, call.take_id) == ("board", "u001", "-")
    for line in ("u001 [title] The Fall", "u002 [chapter] The Walls", "u003 [overlay] 1452",
                 "u004 [speech narrator] The fortress rose.", "u006 [term] Walls", "u007 [speech old_tom] We will not yield."):
        assert line in prompt
    assert "The Fall" in prompt and "ink wash" in prompt and "9:16" in prompt
    assert str(PACE_WORDS["dense"]) in prompt
    assert "old_tom" in prompt and "Old Tom" in prompt and "grey beard" in prompt
    assert "YOUR PREVIOUS DRAFT HAD THESE PROBLEMS" not in prompt
    assert "structured output" in system


def test_retry_prompt_carries_problems():
    r = StubRunner()
    chunk = chunk_units(parse_script(SCRIPT))[0]
    ClaudeBoarder(r).draft(chunk, CAST, Story(title="T"), ["beat 2: picture is blank", "beat 3: bad"])
    prompt = r.calls[0][0]
    assert "YOUR PREVIOUS DRAFT HAD THESE PROBLEMS:" in prompt
    assert "- beat 2: picture is blank" in prompt and "- beat 3: bad" in prompt


def test_schema_shape():
    assert BOARD_SCHEMA["additionalProperties"] is False
    assert set(BOARD_SCHEMA["required"]) == {"beats", "cast"}
    item = BOARD_SCHEMA["properties"]["beats"]["items"]
    assert item["additionalProperties"] is False
    assert set(item["required"]) == {"units", "kind", "picture", "cast", "move"}
    assert item["properties"]["move"]["enum"] == list(MOVES)
    assert item["properties"]["kind"]["enum"] == ["image", "card"]
    stub = BOARD_SCHEMA["properties"]["cast"]["items"]
    assert set(stub["required"]) == {"id", "kind", "name", "description"}


def test_blank_descriptions_asked_for():
    r = StubRunner()
    chunk = chunk_units(parse_script(SCRIPT))[0]
    cast = {"old_tom": CastEntry(kind="character", name="Old Tom"), "narrator": CastEntry(kind="voice", name="Narrator")}
    ClaudeBoarder(r).draft(chunk, cast, Story(title="T"), None)
    prompt = r.calls[0][0]
    assert "- old_tom (character) Old Tom: (no description yet)" in prompt
    assert "every speaking character" in BOARD_SYSTEM and "every recurring place" in BOARD_SYSTEM
    assert "(no description yet)" in BOARD_SYSTEM and "visual description" in BOARD_SYSTEM
    assert "literally" in BOARD_SYSTEM and "metaphors" in BOARD_SYSTEM


from storykit.brain.boarder import PREVIOUS_NOTE, FakeBoarder, _prompt  # noqa: E402
from storykit.models import Beat, Card, Line, Story  # noqa: E402
from storykit.script import parse_script  # noqa: E402


def test_prompt_carries_the_previous_beats():
    units = parse_script("# T\n\n## One\n\nThe fortress rose.\n", {}).units
    previous = [
        Beat(id="b002", kind="card", units=["u002"], card=Card(type="chapter", title="One")),
        Beat(id="b003", kind="image", units=["u003"], picture="A stone fortress at dawn", cast=["fort"],
             move="pan_left", overlay="1453", lines=[Line(speaker="narrator", text="The fortress rose.")]),
    ]
    text = _prompt(units, {}, Story(title="T"), None, previous)
    assert PREVIOUS_NOTE in text
    assert "- card (chapter) One | narration: -" in text
    assert ("- image | narration: NARRATOR: The fortress rose. | overlay: 1453 | picture: A stone fortress at dawn"
            " | cast: fort | move: pan_left") in text
    assert PREVIOUS_NOTE not in _prompt(units, {}, Story(title="T"), None)


def test_fake_boarder_records_calls_and_previous():
    units = parse_script("# T\n\nOne.\n", {}).units
    fake = FakeBoarder()
    fake.draft(units, {}, Story(title="T"), None)
    fake.draft(units, {}, Story(title="T"), None, previous=[])
    assert fake.calls == 2 and fake.previous == [None, []]
