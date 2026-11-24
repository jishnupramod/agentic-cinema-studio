"""Check a story script before it is boarded: the format rules `parse_script` enforces, sentences too long for the
storyboard's pace limit, and lines that look like production notes but would be read aloud (bullet lists,
"Frames"/"Narrator" labels, timecodes). Returns (line, message) pairs; an empty list means the script is fine."""
from __future__ import annotations

import re

from .board import PACE_WORDS, overlay_problems
from .script import ScriptProblem, _blank_comments, parse_script, unescape_exported

_LIST_RE = re.compile(r"^(?:[-*+]|\d{1,3}[.)])\s+\S")
_LABEL_RE = re.compile(r"^(?:\*\*|__)?\s*(frames?|narrator|narration|voice[ -]?over|vo|visuals?|shots?|b-roll|music|"
                       r"sfx|sound|notes?|script notes|tone)\s*:?\s*(?:\*\*|__)?\s*:?$", re.I)
_TIMECODE_RE = re.compile(r"\b\d{1,2}:\d{2}\s*[–—-]\s*\d{1,2}:\d{2}\b|\(\s*\d{1,2}:\d{2}\s*\)")
_NARRATOR_LINE_RE = re.compile(r"^narrator\s*:\s*\S", re.I)


def _note_problems(text: str) -> list[tuple[int, str]]:
    out: list[tuple[int, str]] = []
    for n, raw in enumerate(_blank_comments(unescape_exported(text.replace("\r\n", "\n"))).split("\n"), 1):
        line = raw.strip()
        if not line or line.startswith(">"):
            continue
        if _TIMECODE_RE.search(line):
            out.append((n, "looks like a timecode; it would be read aloud or shown on a card — remove it "
                           "(or move it into an <!-- HTML comment -->)"))
        elif line.startswith("#"):
            continue
        elif _NARRATOR_LINE_RE.match(line):
            out.append((n, "narration needs no NARRATOR: label — write the words on their own"))
        elif _LABEL_RE.match(line):
            out.append((n, f"'{line}' looks like a label; it would be read aloud — remove it"))
        elif _LIST_RE.match(line):
            out.append((n, "a bullet or numbered list item is read aloud — write narration as sentences, "
                           "and keep notes in <!-- HTML comments -->"))
    return out


def check_script(text: str, pace: str) -> list[tuple[int, str]]:
    problems = _note_problems(text)
    try:
        parsed = parse_script(text)
    except ScriptProblem as e:
        problems += e.problems
    else:
        problems += overlay_problems(parsed)
        limit = PACE_WORDS[pace]
        for u in parsed.units:
            if u.kind == "speech" and u.words > limit:
                problems.append((u.line_no, f"a {u.words}-word sentence is over the {pace} pace limit of {limit} "
                                            "words; split it into shorter sentences"))
    seen: set[tuple[int, str]] = set()
    return sorted((p for p in problems if not (p in seen or seen.add(p))), key=lambda p: p[0])
