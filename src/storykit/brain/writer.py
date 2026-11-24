"""ClaudeWriter: one headless `claude` call, allowed to search the web, that writes the narration
script for a topic brief plus the key claims with their sources. Its reply has no authority:
`check_draft` parses the script and checks its length, and `run_write` writes script.md and
sources.md only when the draft passes. FakeWriter is the deterministic, no-LLM stand-in."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from filmkit.brain.runner import BrainCall, ClaudeRunner
from filmkit.project import atomic_write_text

from ..board import overlay_problems
from ..models import Story
from ..project import StoryError, StoryProject
from ..script import ParsedScript, ScriptProblem, parse_script

WORDS_PER_MINUTE = 150
TOLERANCE = 0.25


class Writer(Protocol):
    name: str

    def write(self, brief: str, story: Story, problems: list[str] | None) -> dict: ...


WRITE_SYSTEM = (
    "You are a documentary scriptwriter and researcher. You receive a brief about a topic and write the "
    "narration script for a narrated still-image video: one narrator speaking over a sequence of pictures. "
    "The audience is curious general viewers with no prior knowledge. For a 16:9 story write a long-form "
    "explainer that builds its argument with patience. For a 9:16 story write a short, fast vertical video "
    "whose very first sentence is a hook that makes people stay. Always open with a hook, not a greeting.\n\n"
    "Length: the user message gives a target in spoken words. Land within 10 percent of it. Only spoken "
    "text counts; headings, overlays and card text do not.\n\n"
    "Write the script in this Markdown, exactly:\n"
    "- `# Title` on the first line is the title card. An optional next line `_subtitle_` is its subtitle. "
    "Use exactly one # heading, first.\n"
    "- `## Chapter name` is a chapter card. Use chapters when the runtime is over about 3 minutes; for "
    "shorter stories use none.\n"
    "- `[1452]` or `[1452 — Rumeli Hisarı]` on its own line is a date or place overlay shown on the next "
    "picture. Use one for each historical moment or change of place, and always follow it with narration "
    "(never with a card, a chapter or another overlay).\n"
    "- A blockquote is a key-term or fact card: `> **Term**` then `> body text` on the next line. Use it "
    "for concepts the audience may not know; the bold heading is required. Card text is read on screen, "
    "not spoken.\n"
    "- `NAME: spoken text` is a character line. A paragraph starting with the NAME in capitals and a "
    "colon is spoken by that character; use it sparingly and only for named people.\n"
    "- Any other paragraph is narration, spoken by the narrator. Separate paragraphs with a blank line.\n\n"
    "A narration paragraph must never start with an ALL-CAPS word followed by a colon (for example "
    "\"WWII: ...\"), because that reads as a character line; rephrase it.\n\n"
    "Spoken English, not essay prose: short sentences, one idea each, no parentheses, no bullet lists, no "
    "footnotes, no symbols or abbreviations that are hard to say. Write numbers the way they are said when "
    "the digits would be ambiguous (nineteen eighty-four, three million). Do not use markdown emphasis in "
    "narration.\n\n"
    "Research first: before writing, use the WebSearch tool (and WebFetch to read pages) to look up the "
    "key facts; a draft written without searching the web is rejected. "
    "Accuracy: search the web for every non-trivial fact and check names, dates and numbers against the "
    "sources you read. Never invent quotes. Give historical or real people only words the record supports; "
    "otherwise narrate what they said or did in the narrator's voice. If sources disagree, say so plainly "
    "or leave the detail out. List each key claim with its source in the sources array: chapter is the "
    "exact chapter name it belongs to (an empty string when the script has no chapters), claim is one "
    "sentence, url is a full http or https address you actually visited, title is the page title.\n\n"
    "Reply only through the structured output: script is the complete Markdown script, sources is the "
    "list of claims."
)

WRITE_SCHEMA: dict = {
    "type": "object",
    "additionalProperties": False,
    "required": ["script", "sources"],
    "properties": {
        "script": {"type": "string"},
        "sources": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["chapter", "claim", "url", "title"],
                "properties": {
                    "chapter": {"type": "string"},
                    "claim": {"type": "string"},
                    "url": {"type": "string"},
                    "title": {"type": "string"},
                },
            },
        },
    },
}


def target_words(story: Story) -> int:
    return round(story.minutes * WORDS_PER_MINUTE)


def _prompt(brief: str, story: Story, problems: list[str] | None, previous: str | None) -> str:
    fmt = ("9:16 vertical short (hook in the first sentence)" if story.aspect == "9:16"
           else "16:9 long-form explainer")
    parts = [
        f"Story title: {story.title}",
        f"Aspect: {story.aspect} — {fmt}",
        f"Target length: {story.minutes:g} minutes = about {target_words(story)} spoken words",
        f"Language: {story.language}",
        "Brief:\n" + brief.strip(),
    ]
    if problems:
        parts.append("YOUR PREVIOUS DRAFT HAD THESE PROBLEMS:\n" + "\n".join(f"- {p}" for p in problems))
        if previous:
            parts.append("YOUR PREVIOUS SCRIPT:\n" + previous)
        parts.append("Write the corrected full script and sources.")
    return "\n\n".join(parts)


class ClaudeWriter:
    name = "claude"

    def __init__(self, runner: ClaudeRunner) -> None:
        self.runner = runner
        self.previous: str | None = None
        self.last_searches: int | None = None   # web searches + fetches made by the last write; None = unknown

    def _searches(self) -> int | None:
        stats = getattr(self.runner, "stats", None)
        if stats is None:
            return None
        return stats.web_searches + stats.web_fetches

    def write(self, brief: str, story: Story, problems: list[str] | None) -> dict:
        prompt = _prompt(brief, story, problems, self.previous if problems else None)
        before = self._searches()
        out = self.runner.ask(prompt, WRITE_SCHEMA, WRITE_SYSTEM, BrainCall("write", "-", "-"),
                              tools=("Read", "WebSearch", "WebFetch"))
        after = self._searches()
        self.last_searches = None if before is None or after is None else after - before
        script = out.get("script") if isinstance(out, dict) else None
        self.previous = script if isinstance(script, str) else None
        return out


_FILLER_WORDS = ("Time passed and the people went on with their quiet lives while the world "
                 "around them slowly changed").split()


def _sentence(n: int, offset: int) -> str:
    ws = [_FILLER_WORDS[(offset + i) % len(_FILLER_WORDS)] for i in range(n)]
    ws[0] = ws[0].capitalize()
    return " ".join(ws) + "."


class FakeWriter:
    """Deterministic, no LLM: a fixed skeleton exercising every card type, padded with neutral
    narration sentences to exactly the target word count."""

    name = "fake"

    def write(self, brief: str, story: Story, problems: list[str] | None) -> dict:
        target = target_words(story)
        fixed = [
            "# {t}\n\n_A fake story_\n".format(t=story.title),
            "## The Beginning\n",
            "[1452 — Somewhere]\n",
            "The first sentence draws the viewer in.",
            "> **Fake term**\n> A short definition shown on a card.\n",
            "OLD TOM: We stay right here.",
            "## The End\n",
        ]
        spoken = sum(len(x.split()) for x in ("The first sentence draws the viewer in.",
                                                "We stay right here."))
        left = max(target - spoken, 10)
        fillers: list[str] = []
        k = 0
        while left > 0:
            n = min(10, left)
            fillers.append(_sentence(n, k))
            left -= n
            k += n
        half = len(fillers) // 2
        blocks = fixed[:4] + [" ".join(fillers[:half]) or _sentence(1, 0)] + fixed[4:6] \
            + [fixed[6], " ".join(fillers[half:]) or _sentence(1, 0)]
        script = "\n\n".join(b.rstrip("\n") for b in blocks) + "\n"
        return {"script": script,
                "sources": [{"chapter": "The Beginning", "claim": "The first fake claim.",
                             "url": "https://example.org/one", "title": "Example one"},
                            {"chapter": "The End", "claim": "The second fake claim.",
                             "url": "https://example.org/two", "title": "Example two"}]}


def check_draft(raw: dict, story: Story) -> tuple[ParsedScript | None, list[str]]:
    problems: list[str] = []
    script = raw.get("script") if isinstance(raw, dict) else None
    if not isinstance(script, str) or not script.strip():
        return None, ["the reply has no script text"]
    parsed: ParsedScript | None = None
    try:
        parsed = parse_script(script)
        found = overlay_problems(parsed)
        if found:
            raise ScriptProblem(found)
    except ScriptProblem as e:
        parsed = None
        problems += [f"line {n}: {msg}" for n, msg in e.problems]
    if parsed is not None:
        target = target_words(story)
        words = parsed.speech_words()
        if not (target * (1 - TOLERANCE) <= words <= target * (1 + TOLERANCE)):
            problems.append(f"the script has {words} spoken words; the target is {target} "
                            f"(allowed {round(target * (1 - TOLERANCE))} to {round(target * (1 + TOLERANCE))})")
    sources = raw.get("sources") if isinstance(raw, dict) else None
    if not isinstance(sources, list):
        problems.append("sources must be a list")
        sources = []
    elif not sources:
        problems.append("the draft lists no sources")
    for i, s in enumerate(sources, 1):
        if not isinstance(s, dict):
            problems.append(f"source {i} is not an object")
            continue
        for key in ("claim", "title"):
            if not isinstance(s.get(key), str) or not s[key].strip():
                problems.append(f"source {i} has no {key}")
        if not isinstance(s.get("chapter"), str):
            problems.append(f"source {i} chapter must be a string (empty when there are no chapters)")
        url = s.get("url")
        if not isinstance(url, str) or not url.startswith(("http://", "https://")):
            problems.append(f"source {i} url '{url}' is not an http or https address")
    return (parsed if not problems else None), problems


def sources_markdown(title: str, sources: list[dict]) -> str:
    groups: dict[str, list[dict]] = {}
    for s in sources:
        groups.setdefault(s.get("chapter", "").strip() or "General", []).append(s)
    out = [f"# Sources — {title}\n"]
    for chapter, items in groups.items():
        out.append(f"## {chapter}\n")
        out.append("\n".join(f"- {s['claim']} — [{s['title']}]({s['url']})" for s in items) + "\n")
    return "\n".join(out)


@dataclass(frozen=True)
class WriteResult:
    parsed: ParsedScript
    sources: list[dict]


NO_SEARCH_PROBLEM = ("the script was written without searching the web — search for the key facts first and "
                     "list the pages you actually read as sources")


def _checked(raw: dict, story: Story, writer: Writer) -> tuple[ParsedScript | None, list[str]]:
    """check_draft plus the research rule: a writer that reports zero web searches (a real brain call) wrote
    from memory, which the spec does not allow. A writer that can't tell (fakes) is not held to it."""
    parsed, problems = check_draft(raw, story)
    if getattr(writer, "last_searches", None) == 0:
        problems = [*problems, NO_SEARCH_PROBLEM]
    return parsed, problems


def run_write(project: StoryProject, writer: Writer, *, force: bool = False) -> WriteResult:
    if not project.brief_path.is_file():
        raise StoryError("no brief.md — this story was made from a script; edit script.md instead")
    if project.script_path.exists() and not force:
        raise StoryError("script.md already exists — use --force to write a new one "
                         "(the old one is kept as script.prev.md)")
    brief = project.brief_path.read_text(encoding="utf-8")
    story = project.story
    raw = writer.write(brief, story, None)
    parsed, problems = _checked(raw, story, writer)
    if problems:
        raw = writer.write(brief, story, problems)
        parsed, problems = _checked(raw, story, writer)
    if problems:
        raise StoryError("the draft script broke these rules:\n" + "\n".join(f"- {p}" for p in problems))
    sources = list(raw["sources"])
    script_text = raw["script"].rstrip("\n") + "\n"
    sources_text = sources_markdown(story.title, sources)
    if project.script_path.exists():
        atomic_write_text(project.root / "script.prev.md", project.script_path.read_text(encoding="utf-8"))
    if project.sources_path.exists():
        atomic_write_text(project.root / "sources.prev.md", project.sources_path.read_text(encoding="utf-8"))
    atomic_write_text(project.script_path, script_text)
    atomic_write_text(project.sources_path, sources_text)
    return WriteResult(parsed, sources)
