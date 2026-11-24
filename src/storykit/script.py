"""Deterministic parsing of script.md into ordered units (cards, overlays, spoken sentences)."""

from __future__ import annotations

import hashlib
import html
import re
from dataclasses import dataclass
from typing import Literal

UnitKind = Literal["title", "chapter", "overlay", "term", "speech"]

NARRATOR = "narrator"

_COMMENT_RE = re.compile(r"<!--.*?-->", re.S)
_MD_ESCAPE_RE = re.compile(r"\\([!-/:-@\[-`{-~])")
_HEADING_RE = re.compile(r"^(#+)(?:\s+(.*))?$")
_OVERLAY_RE = re.compile(r"^\[(.*)\]$")
_SUBTITLE_RE = re.compile(r"^(?:_(?!_)(.+)_|\*(?!\*)(.+)\*)$")
_TERM_RE = re.compile(r"^\*\*(.+?)\*\*\s*(.*)$", re.S)
_SPEAKER_RE = re.compile(r"^([A-Z][A-Z0-9 .'’-]{0,40}):\s+(\S.*)$", re.S)

_ABBREVIATIONS = frozenset(
    "mr mrs ms dr st jr sr prof rev fr gen col capt lt sgt mt no vs etc e.g i.e c ca approx fig vol".split()
)
_CLOSERS = "\"”’')]"
_OPENERS = "\"“‘'([“"
_BREAK_RE = re.compile(r"[.!?…][\"”’')\]]*(?=\s)")


@dataclass(frozen=True)
class Unit:
    id: str
    kind: UnitKind
    text: str
    line_no: int
    speaker: str = ""
    label: str = ""
    heading: str = ""
    subtitle: str = ""

    @property
    def words(self) -> int:
        return len(self.text.split()) if self.kind == "speech" else 0


class ScriptProblem(Exception):
    def __init__(self, problems: list[tuple[int, str]]):
        self.problems = problems
        super().__init__("; ".join(f"line {n}: {msg}" for n, msg in problems))


@dataclass(frozen=True)
class ParsedScript:
    units: list[Unit]

    @property
    def title(self) -> Unit | None:
        for u in self.units:
            if u.kind == "title":
                return u
        return None

    def speech_words(self) -> int:
        return sum(u.words for u in self.units)

    def speakers(self) -> dict[str, str]:
        out: dict[str, str] = {}
        for u in self.units:
            if u.kind == "speech" and u.speaker != NARRATOR and u.speaker not in out:
                out[u.speaker] = u.label
        return out


def slug(label: str) -> str:
    return re.sub(r"[\W_]+", "_", label.casefold()).strip("_")


def script_hash(text: str) -> str:
    return hashlib.sha256(text.replace("\r\n", "\n").encode("utf-8")).hexdigest()


def _norm_name(s: str) -> str:
    return " ".join(s.casefold().split())


def _strip_emphasis(text: str) -> str:
    text = re.sub(r"\*\*(?=\S)(.+?)(?<=\S)\*\*", r"\1", text)
    text = re.sub(r"(?<!\w)__(?=\S)(.+?)(?<=\S)__(?!\w)", r"\1", text)
    text = re.sub(r"\*(?=[^\s*])([^*]+?)(?<=[^\s*])\*", r"\1", text)
    text = re.sub(r"(?<!\w)_(?=[^\s_])(.+?)(?<=[^\s_])_(?!\w)", r"\1", text)
    text = re.sub(r"`(?=\S)([^`]+?)(?<=\S)`", r"\1", text)
    return " ".join(text.split())


def split_sentences(text: str) -> list[str]:
    text = text.strip()
    out: list[str] = []
    start = 0
    for m in _BREAK_RE.finditer(text):
        rest = text[m.end():].lstrip()
        if not rest or not (rest[0].isupper() or rest[0].isdigit() or rest[0] in _OPENERS):
            continue
        head = text[start:m.end()]
        token = head.split()[-1].rstrip(_CLOSERS)
        if token.endswith("."):
            word = token.rstrip(".").lstrip(_OPENERS).casefold()
            if word in _ABBREVIATIONS or (len(word) == 1 and word.isalpha()):
                continue
        out.append(head.strip())
        start = m.end()
    tail = text[start:].strip()
    if tail:
        out.append(tail)
    return out


def unescape_exported(text: str) -> str:
    """Undo the escaping Markdown exporters add (`\\]` for `]`, `&#91;` for `[`, `&amp;` for `&`), line by line so
    line numbers never move. Only backslashes before ASCII punctuation are escapes; others stay."""
    return "\n".join(html.unescape(_MD_ESCAPE_RE.sub(r"\1", line)).replace("\n", " ")
                     for line in text.split("\n"))


def _blank_comments(text: str) -> str:
    return _COMMENT_RE.sub(lambda m: "\n" * m.group(0).count("\n"), text)


def parse_script(text: str, cast_names: dict[str, str] | None = None) -> ParsedScript:
    text = unescape_exported(text.replace("\r\n", "\n"))
    lines = _blank_comments(text).split("\n")
    by_name = {_norm_name(name): cid for cid, name in (cast_names or {}).items()}
    units: list[Unit] = []
    problems: list[tuple[int, str]] = []

    def add(kind: UnitKind, body: str, line_no: int, **kw: str) -> None:
        units.append(Unit(id=f"u{len(units) + 1:03d}", kind=kind, text=body, line_no=line_no, **kw))

    para: list[str] = []
    para_line = 0
    quote: list[str] = []
    quote_line = 0

    def flush_para() -> None:
        nonlocal para
        if not para:
            return
        joined = " ".join(para)
        speaker, label, body = NARRATOR, "", joined
        m = _SPEAKER_RE.match(joined)
        if m and re.search(r"[A-Z]", m.group(1)) and not re.search(r"[a-z]", m.group(1)):
            label = m.group(1).strip()
            speaker = by_name.get(_norm_name(label)) or slug(label)
            body = m.group(2)
        for sentence in split_sentences(_strip_emphasis(body)):
            add("speech", sentence, para_line, speaker=speaker, label=label)
        para = []

    def flush_quote() -> None:
        nonlocal quote
        if not quote:
            return
        m = _TERM_RE.match(" ".join(quote).strip())
        if m:
            add("term", m.group(2).strip(), quote_line, heading=m.group(1).strip())
        else:
            problems.append((quote_line, "a key-term card starts with **Heading**"))
        quote = []

    def next_nonblank(i: int) -> int | None:
        for j in range(i + 1, len(lines)):
            if lines[j].strip():
                return j
        return None

    skip: set[int] = set()
    for i, raw in enumerate(lines):
        n = i + 1
        line = raw.strip()
        if i in skip:
            continue
        if not line:
            flush_para()
            flush_quote()
            continue
        if line.startswith(">"):
            flush_para()
            part = line[1:].strip()
            if not quote:
                quote_line = n
            if part:
                quote.append(part)
            elif not quote:
                quote.append("")
            continue
        flush_quote()
        h = _HEADING_RE.match(line)
        if h:
            flush_para()
            level, name = len(h.group(1)), (h.group(2) or "").strip()
            if level > 2:
                problems.append((n, "only # and ## headings are used"))
            elif not name:
                problems.append((n, "heading has no text"))
            elif level == 2:
                add("chapter", name, n)
            elif units:
                problems.append((n, "title must be the first line (only one # heading)"))
            else:
                subtitle = ""
                j = next_nonblank(i)
                if j is not None:
                    sm = _SUBTITLE_RE.match(lines[j].strip())
                    if sm:
                        subtitle = (sm.group(1) or sm.group(2)).strip()
                        skip.add(j)
                add("title", name, n, subtitle=subtitle)
            continue
        o = _OVERLAY_RE.match(line)
        if o:
            flush_para()
            body = o.group(1).strip()
            if body:
                add("overlay", body, n)
            else:
                problems.append((n, "overlay is empty"))
            continue
        if not para:
            para_line = n
        para.append(line)
    flush_para()
    flush_quote()

    if not any(u.kind == "speech" for u in units):
        problems.append((1, "the script has no narration or dialogue"))
    if problems:
        raise ScriptProblem(problems)
    return ParsedScript(units=units)
