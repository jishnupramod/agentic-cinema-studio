import pytest

from storykit.script import (
    ParsedScript,
    ScriptProblem,
    Unit,
    parse_script,
    script_hash,
    slug,
    split_sentences,
)

FULL = """# The Fall of Constantinople
_A siege in 1453_

## Prologue

[1452 — Rumeli Hisarı]

The fortress rose in four months. It cut the strait.

> **Theodosian Walls**
> Three layers of stone, older than the empire's memory.

OLD TOM: We *will not* yield. Not today!

## The Siege
Cannons roared.
"""


def test_full_example():
    p = parse_script(FULL, cast_names={"tom": "Old Tom"})
    got = [(u.id, u.kind, u.text, u.speaker, u.line_no) for u in p.units]
    assert got == [
        ("u001", "title", "The Fall of Constantinople", "", 1),
        ("u002", "chapter", "Prologue", "", 4),
        ("u003", "overlay", "1452 — Rumeli Hisarı", "", 6),
        ("u004", "speech", "The fortress rose in four months.", "narrator", 8),
        ("u005", "speech", "It cut the strait.", "narrator", 8),
        ("u006", "term", "Three layers of stone, older than the empire's memory.", "", 10),
        ("u007", "speech", "We will not yield.", "tom", 13),
        ("u008", "speech", "Not today!", "tom", 13),
        ("u009", "chapter", "The Siege", "", 15),
        ("u010", "speech", "Cannons roared.", "narrator", 16),
    ]
    assert p.units[0].subtitle == "A siege in 1453"
    assert p.units[5].heading == "Theodosian Walls"
    assert p.units[6].label == "OLD TOM"
    assert p.title is p.units[0]


def test_subtitle_asterisk_form():
    p = parse_script("# T\n*Sub*\n\nHello there.\n")
    assert p.units[0].subtitle == "Sub"
    assert [u.kind for u in p.units] == ["title", "speech"]


def test_subtitle_after_blank_line():
    p = parse_script("# T\n\n_Sub_\n\nHello there.\n")
    assert p.units[0].subtitle == "Sub"


def test_no_subtitle_when_plain_text_follows():
    p = parse_script("# T\nHello there.\n")
    assert p.units[0].subtitle == ""
    assert p.units[1].text == "Hello there."


def test_title_not_first():
    with pytest.raises(ScriptProblem) as e:
        parse_script("Hello there.\n\n# Late\n")
    assert e.value.problems == [(3, "title must be the first line (only one # heading)")]


def test_two_titles():
    with pytest.raises(ScriptProblem) as e:
        parse_script("# One\n\n# Two\n\nHi there.\n")
    assert e.value.problems == [(3, "title must be the first line (only one # heading)")]


def test_deep_heading():
    with pytest.raises(ScriptProblem) as e:
        parse_script("Hi there.\n\n### Deep\n")
    assert (3, "only # and ## headings are used") in e.value.problems


def test_empty_overlay():
    with pytest.raises(ScriptProblem) as e:
        parse_script("Hi there.\n\n[  ]\n")
    assert e.value.problems[0][0] == 3


def test_term_without_bold_heading():
    with pytest.raises(ScriptProblem) as e:
        parse_script("Hi there.\n\n> plain quote\n")
    assert e.value.problems == [(3, "a key-term card starts with **Heading**")]


def test_term_body_across_lines():
    p = parse_script("Hi.\n\n> **Term** first part\n> second part\n> third\n")
    t = p.units[1]
    assert (t.kind, t.heading, t.text, t.line_no) == ("term", "Term", "first part second part third", 3)


def test_character_resolved_by_cast_name():
    p = parse_script("OLD TOM: Hello.\n", cast_names={"tom": "Old  Tom"})
    assert p.units[0].speaker == "tom"


def test_character_by_slug_when_unknown():
    p = parse_script("OLD TOM: Hello.\n", cast_names={"x": "Other"})
    assert p.units[0].speaker == "old_tom"
    assert p.units[0].label == "OLD TOM"


def test_uppercase_note_is_character_but_mixed_case_is_narration():
    p = parse_script("NOTE: lowercase words here.\n\nNote: this is narration.\n")
    assert (p.units[0].speaker, p.units[0].text) == ("note", "lowercase words here.")
    assert (p.units[1].speaker, p.units[1].text) == ("narrator", "Note: this is narration.")


def test_numeric_label_is_narration():
    p = parse_script("1453: the year it fell.\n")
    assert p.units[0].speaker == "narrator"


@pytest.mark.parametrize(
    "text,n",
    [
        ("Dr. Turing arrived. He was late.", 2),
        ("In c. 1450 the walls stood.", 1),
        ("J. R. R. Tolkien wrote it.", 1),
        ("It cost 7.5 million. Then it fell.", 2),
        ('He said "Go." Then silence.', 2),
        ("Really?! Yes.", 2),
        ("The end…  And then", 2),
        ("e.g. this one", 1),
    ],
)
def test_split_sentences(text, n):
    assert len(split_sentences(text)) == n


def test_split_sentences_content():
    assert split_sentences("Dr. Turing arrived. He was late.") == ["Dr. Turing arrived.", "He was late."]


def test_emphasis_removed_but_not_in_words():
    p = parse_script("It was **very** _old_ and `odd`. Use snake_case, don't fret.\n")
    assert [u.text for u in p.units] == ["It was very old and odd.", "Use snake_case, don't fret."]


def test_html_comment_spanning_lines():
    p = parse_script("First one.\n<!-- hidden\nmore hidden -->\n\nSecond one.\n")
    assert [(u.text, u.line_no) for u in p.units] == [("First one.", 1), ("Second one.", 5)]


def test_crlf_input():
    p = parse_script("# T\r\n\r\nHello there.\r\nSecond line.\r\n")
    assert [(u.kind, u.line_no) for u in p.units] == [("title", 1), ("speech", 3), ("speech", 3)]
    assert p.units[1].text == "Hello there."


def test_no_speech_is_problem():
    with pytest.raises(ScriptProblem) as e:
        parse_script("# Only a title\n")
    assert "the script has no narration or dialogue" in str(e.value)


def test_several_problems_reported_together():
    with pytest.raises(ScriptProblem) as e:
        parse_script("Hi.\n\n### A\n\n[ ]\n\n> nope\n")
    assert [n for n, _ in e.value.problems] == [3, 5, 7]
    assert str(e.value).startswith("line 3: only # and ## headings are used; line 5: ")


@pytest.mark.parametrize(
    "label,want",
    [("OLD TOM", "old_tom"), ("  Dr. Who?! ", "dr_who"), ("A--B", "a_b"), ("Zoë", "zoë")],
)
def test_slug(label, want):
    assert slug(label) == want


def test_script_hash_ignores_crlf():
    assert script_hash("a\r\nb\r\n") == script_hash("a\nb\n")
    assert script_hash("a") != script_hash("b")
    assert len(script_hash("a")) == 64


def test_speakers_and_speech_words():
    p = parse_script("Narration here now.\n\nOLD TOM: Hi you.\n\nTOM X: Yo.\n\nOLD TOM: Again.\n", {"t": "tom x"})
    assert p.speakers() == {"old_tom": "OLD TOM", "t": "TOM X"}
    assert p.speech_words() == 3 + 2 + 1 + 1


def test_unit_words_and_types():
    p = parse_script("# T\n\nOne two three.\n")
    assert isinstance(p, ParsedScript)
    assert p.units[0].words == 0 and p.units[1].words == 3
    assert isinstance(p.units[1], Unit)
    assert parse_script("Hi.\n").title is None


# --- exporter escaping ----------------------------------------------------------------------------------------

def test_exported_escapes_are_undone():
    from storykit.script import parse_script
    text = ("# The Cold War\n\n*Forty years on the edge*\n\nImagine a war.\n\n"
            "&#91;1945 — Europe\\]\n\nThe war is over. Q&amp;A \\*really\\* matters.\n\n"
            "\\[1949\\]\n\nA bomb.\n")
    units = parse_script(text).units
    overlays = [(u.text, u.line_no) for u in units if u.kind == "overlay"]
    assert overlays == [("1945 — Europe", 7), ("1949", 11)]
    spoken = [u.text for u in units if u.kind == "speech"]
    assert "Q&A really matters." in spoken
    assert not any("&#" in s or "\\" in s for s in spoken)


def test_unescape_keeps_lines_and_plain_text():
    from storykit.script import unescape_exported
    assert unescape_exported("a\\]b\n&#91;x\\]\nAT&T and R&D") == "a]b\n[x]\nAT&T and R&D"
    assert unescape_exported("one&#10;two\nthree").count("\n") == 1          # a coded newline never adds a line
    assert unescape_exported("C:\\\\path \\n stays") == "C:\\path \\n stays"  # only punctuation escapes go
