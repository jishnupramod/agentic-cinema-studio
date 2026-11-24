from pathlib import Path

from PIL import Image

from filmkit.brain.sheet_pick import (PICK_SCHEMA, PICK_SYSTEM, ClaudeSheetPicker, FakeSheetPicker, SheetPick,
                                      SheetSubject)


class StubRunner:
    def __init__(self, reply):
        self.reply, self.calls, self.stats = reply, [], None

    def ask(self, prompt, schema, system, call):
        self.calls.append((prompt, schema, system, call))
        return self.reply


def _png(path: Path, size=(1200, 700)) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, (90, 120, 160)).save(path)
    return path


def _cands(tmp_path):
    d = tmp_path / "bible/locations/home/sheets"
    return [("s001", _png(d / "s001.png")), ("s002", _png(d / "s002.png"))]


HOME = SheetSubject(id="home", kind="place", name="Home", description="a small cottage by a pine forest",
                    title="Rain Day", style="hand-drawn 2D animation")


def test_prompt_names_subject_project_and_downsized_candidates(tmp_path):
    r = StubRunner({"choice": "s002", "reason": "clear roofline", "description_rewrite": ""})
    pick = ClaudeSheetPicker(r, 512).pick(HOME, _cands(tmp_path))
    assert pick == SheetPick("s002", "clear roofline")
    prompt, schema, system, call = r.calls[0]
    assert schema is PICK_SCHEMA and system == PICK_SYSTEM
    assert "animated film" in system and "one parallel batch" in system
    assert (call.kind, call.shot_id, call.take_id) == ("sheet_pick", "home", "-")
    review = tmp_path / "bible/locations/home/sheets/.review"
    assert f"s001: {review / 's001_512.jpg'}" in prompt and (review / "s002_512.jpg").is_file()
    for s in ("Rain Day", "hand-drawn 2D animation", "home", "place", "Home", "a small cottage by a pine forest"):
        assert s in prompt


def test_empty_style_reads_none_given(tmp_path):
    r = StubRunner({"choice": "s001", "reason": "ok", "description_rewrite": ""})
    ClaudeSheetPicker(r, 256).pick(SheetSubject("home", "place", "Home", "a cottage", "T", ""), _cands(tmp_path))
    assert "Style: (none given)" in r.calls[0][0]


def test_unknown_choice_falls_back_to_first(tmp_path):
    r = StubRunner({"choice": "s099", "reason": "?", "description_rewrite": ""})
    pick = ClaudeSheetPicker(r, 256).pick(HOME, _cands(tmp_path))
    assert pick == SheetPick("s001", "picker returned an unknown id: s099")


def test_none_carries_the_rewrite(tmp_path):
    r = StubRunner({"choice": "none", "reason": "drew a castle", "description_rewrite": "a one-storey stone cottage"})
    assert ClaudeSheetPicker(r, 256).pick(HOME, _cands(tmp_path)) == SheetPick(
        None, "drew a castle", "a one-storey stone cottage")


def test_fake_picker_says_none_once_for_listed_ids(tmp_path):
    c = _cands(tmp_path)
    f = FakeSheetPicker({"home"})
    assert f.pick(HOME, c) == SheetPick(None, "fake none", "a small cottage by a pine forest (literal)")
    assert f.pick(HOME, c) == SheetPick("s001", "fake pick")
    assert FakeSheetPicker().pick(HOME, c).take_id == "s001"


def test_pick_system_asks_for_appearance_only_rewrites():
    assert "only the subject's appearance" in PICK_SYSTEM
    assert "no views, layout, background, lighting or art style" in PICK_SYSTEM
