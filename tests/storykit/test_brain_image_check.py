from pathlib import Path

from storykit.brain.image_check import (CHECK_SCHEMA, CHECK_SYSTEM, ClaudeImageChecker, FakeImageChecker)
from storykit.models import Beat, CastEntry, Line, Story

from .conftest import png


class StubRunner:
    def __init__(self, reply):
        self.reply, self.calls, self.stats = reply, [], None

    def ask(self, prompt, schema, system, call):
        self.calls.append((prompt, schema, system, call))
        return self.reply


def _beat():
    return Beat(id="b002", kind="image", picture="Tom on the wall", cast=["tom"], move="pan_left",
                lines=[Line(speaker="narrator", text="He waited."), Line(speaker="tom", text="Now.")])


def test_prompt_uses_downsized_paths_and_recomputes_verdict(tmp_path):
    img = png(tmp_path / "beats/b002/images/i001.png", (2000, 1000))
    sheet = png(tmp_path / "cast/tom/sheet.png", (2000, 1000))
    reply = {"verdict": "pass", "problems": [{"severity": "blocker", "what": "no Tom"},
                                              {"severity": "minor", "what": "soft"}],
             "prompt_rewrite": "ink. Tom on the wall, centred", "rationale": "missing"}
    r = StubRunner(reply)
    v = ClaudeImageChecker(r, 512).check(Story(title="T", style="ink"), _beat(), img,
                                         [(CastEntry(kind="character", name="Old Tom"), sheet)], "the prompt")
    assert v.verdict == "fail" and v.prompt_rewrite.startswith("ink.") and len(v.problems) == 2
    prompt, schema, system, call = r.calls[0]
    assert schema is CHECK_SCHEMA and system == CHECK_SYSTEM
    assert (call.kind, call.shot_id, call.take_id) == ("image_check", "b002", "i001")
    small = tmp_path / "beats/b002/images/.review/i001_512.jpg"
    assert small.is_file() and str(small) in prompt
    assert str(tmp_path / "beats/b002/images/.review/tom/sheet_512.jpg") in prompt
    assert str(img) not in prompt.replace(str(small), "") and str(sheet) not in prompt
    for s in ("Old Tom", "character", "pan_left", "Tom on the wall", "He waited. Now.", "the prompt", "ink"):
        assert s in prompt
    assert "one parallel batch" in system


def test_only_minors_passes(tmp_path):
    img = png(tmp_path / "i001.png")
    r = StubRunner({"verdict": "fail", "problems": [{"severity": "minor", "what": "x"}],
                    "prompt_rewrite": "ignored", "rationale": ""})
    v = ClaudeImageChecker(r, 256).check(Story(title="T"), _beat(), img, [], "p")
    assert v.verdict == "pass" and v.prompt_rewrite == ""


def test_fake_checker(tmp_path):
    c = FakeImageChecker({"b002"})
    img = Path("x")
    b = _beat()
    first = c.check(Story(title="T"), b, img, [], "P")
    assert first.verdict == "fail" and first.prompt_rewrite == "P (revised)" and first.problems[0].severity == "blocker"
    assert c.check(Story(title="T"), b, img, [], "P").verdict == "pass"


def test_move_fix_schema_and_verdict(tmp_path):
    from storykit.models import Move
    from typing import get_args
    assert CHECK_SCHEMA["properties"]["move_fix"]["enum"] == [*get_args(Move), ""]
    assert "move_fix" in CHECK_SCHEMA["required"] and "move_fix" in CHECK_SYSTEM
    img = png(tmp_path / "i001.png")
    blocker = [{"severity": "blocker", "what": "cropped"}]
    v = ClaudeImageChecker(StubRunner({"verdict": "fail", "problems": blocker, "prompt_rewrite": "p",
                                       "rationale": "", "move_fix": "still"}), 256).check(
        Story(title="T"), _beat(), img, [], "p")
    assert v.move_fix == "still"
    v = ClaudeImageChecker(StubRunner({"verdict": "fail", "problems": blocker, "prompt_rewrite": "p",
                                       "rationale": "", "move_fix": "zoom_zoom"}), 256).check(
        Story(title="T"), _beat(), img, [], "p")
    assert v.move_fix == ""
    v = ClaudeImageChecker(StubRunner({"verdict": "pass", "problems": [], "prompt_rewrite": "",
                                       "rationale": "", "move_fix": "still"}), 256).check(
        Story(title="T"), _beat(), img, [], "p")
    assert v.move_fix == ""


def test_move_fix_equal_to_current_move_is_dropped(tmp_path):
    img = png(tmp_path / "i001.png")
    r = StubRunner({"verdict": "fail", "problems": [{"severity": "blocker", "what": "cropped"}],
                    "prompt_rewrite": "p", "rationale": "", "move_fix": "pan_left"})
    v = ClaudeImageChecker(r, 256).check(Story(title="T"), _beat(), img, [], "p")  # the beat's move is pan_left
    assert v.verdict == "fail" and v.move_fix == ""
