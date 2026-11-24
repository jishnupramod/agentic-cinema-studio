from storykit.script_check import check_script

GOOD = """# The Cold War
_A war without battles_

[1945 — Berlin]

The war is over. Two winners meet among the ruins.

> **Iron Curtain**
> The line that split Europe in two.

KHRUSHCHEV: We will bury you.

<!-- Frames: a spinning globe, half red and half blue (0:00–0:15)
- notes in comments are ignored -->
The world holds its breath for forty years.
"""


def lines(problems):
    return [n for n, _ in problems]


def test_a_clean_script_has_no_problems():
    assert check_script(GOOD, "normal") == []


def test_notes_bullets_labels_and_timecodes_are_flagged():
    text = """# Title

Oct 5, 2026 · @Someone

## Scene 1 · The hook (0:00–0:15)

**Frames**

- Black screen.
1. A spinning globe.

Narrator:

NARRATOR: Imagine a war.
"""
    problems = dict(check_script(text, "normal"))
    assert "timecode" in problems[5]
    assert "label" in problems[7] and "Frames" in problems[7]
    assert "list" in problems[9] and "list" in problems[10]
    assert "label" in problems[12]
    assert "NARRATOR:" in problems[14]
    assert 3 not in problems                       # a byline is plain narration; it can't be told apart


def test_long_sentences_are_over_the_pace_limit():
    long = " ".join(["Word"] + ["word"] * 30) + "."
    text = f"# T\n\nShort one. {long}\n"
    problems = check_script(text, "normal")
    assert lines(problems) == [3]
    assert "31-word sentence" in problems[0][1] and "normal pace limit of 30" in problems[0][1]
    assert check_script(text, "sparse") == []                       # sparse allows 45
    assert lines(check_script(f"# T\n\n{' '.join(['w'] * 19)}.\n", "dense")) == [3]   # dense allows 18


def test_parse_errors_and_overlay_rules_are_reported():
    msgs = dict(check_script("# T\n\n### Deep\n\n# Again\n\nSome words.\n", "normal"))
    assert "only # and ## headings" in msgs[3]
    assert "title must be the first line" in msgs[5]
    msgs = dict(check_script("# T\n\n[1945]\n\n## Chapter\n\nSome words.\n", "normal"))
    assert "must be followed by narration" in msgs[3]


def test_problems_come_in_line_order_without_duplicates():
    text = "# T\n\n- one\n- two\n\nWords here.\n"
    problems = check_script(text, "normal")
    assert lines(problems) == sorted(lines(problems))
    assert lines(problems) == [3, 4]


def test_a_script_with_no_speech():
    msgs = check_script("# Only a title\n", "normal")
    assert any("no narration" in m for _, m in msgs)


def test_exported_captions_pass_the_check():
    text = "# T\n\nIntro words.\n\n&#91;1945 — Europe\\]\n\nThe war is over.\n"
    assert check_script(text, "normal") == []
    assert lines(check_script("# T\n\n\\- an escaped bullet\n\nWords.\n", "normal")) == [3]
