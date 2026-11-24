from storykit.brain.sheet_pick import PICK_SCHEMA, PICK_SYSTEM, ClaudeSheetPicker, FakeSheetPicker, SheetPick
from storykit.models import CastEntry, Story

from .conftest import png


class StubRunner:
    def __init__(self, reply):
        self.reply, self.calls, self.stats = reply, [], None

    def ask(self, prompt, schema, system, call):
        self.calls.append((prompt, schema, system, call))
        return self.reply


def _cands(tmp_path):
    d = tmp_path / "cast/tom/sheets"
    return [("s001", png(d / "s001.png", (2000, 1000))), ("s002", png(d / "s002.png", (2000, 1000)))]


ENTRY = CastEntry(kind="character", name="Old Tom", description="a grey-bearded sailor")


def test_prompt_lists_downsized_paths_and_description(tmp_path):
    r = StubRunner({"choice": "s002", "reason": "clean views", "description_rewrite": ""})
    pick = ClaudeSheetPicker(r, 512).pick(Story(title="T", style="ink"), "tom", ENTRY, _cands(tmp_path))
    assert pick == SheetPick("s002", "clean views")
    prompt, schema, system, call = r.calls[0]
    assert schema is PICK_SCHEMA and system == PICK_SYSTEM and "one parallel batch" in system
    assert (call.kind, call.shot_id, call.take_id) == ("sheet_pick", "tom", "-")
    review = tmp_path / "cast/tom/sheets/.review"
    assert f"s001: {review / 's001_512.jpg'}" in prompt and f"s002: {review / 's002_512.jpg'}" in prompt
    assert (review / "s001_512.jpg").is_file()
    for s in ("a grey-bearded sailor", "Old Tom", "character", "tom", "ink", "T"):
        assert s in prompt
    assert str(tmp_path / "cast/tom/sheets/s001.png") not in prompt


def test_unknown_id_falls_back_to_first(tmp_path):
    r = StubRunner({"choice": "s099", "reason": "?", "description_rewrite": ""})
    pick = ClaudeSheetPicker(r, 256).pick(Story(title="T"), "tom", ENTRY, _cands(tmp_path))
    assert pick.take_id == "s001" and pick.reason == "picker returned an unknown id: s099"


def test_none_carries_rewrite(tmp_path):
    r = StubRunner({"choice": "none", "reason": "drew a literal cat", "description_rewrite": "a man with grey hair"})
    pick = ClaudeSheetPicker(r, 256).pick(Story(title="T"), "tom", ENTRY, _cands(tmp_path))
    assert pick == SheetPick(None, "drew a literal cat", "a man with grey hair")


def test_fake_picker(tmp_path):
    c = _cands(tmp_path)
    f = FakeSheetPicker({"tom"})
    assert f.pick(Story(title="T"), "tom", ENTRY, c) == SheetPick(None, "fake none", "a grey-bearded sailor (literal)")
    assert f.pick(Story(title="T"), "tom", ENTRY, c) == SheetPick("s001", "fake pick")
    assert FakeSheetPicker().pick(Story(title="T"), "x", ENTRY, c).take_id == "s001"
