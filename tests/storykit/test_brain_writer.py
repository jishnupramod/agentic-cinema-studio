import pytest
from filmkit.brain.runner import RunnerStats

from storykit.brain.writer import (WORDS_PER_MINUTE, WRITE_SCHEMA, WRITE_SYSTEM, ClaudeWriter, FakeWriter,
                                   check_draft, run_write, sources_markdown, target_words)
from storykit.models import Story
from storykit.project import StoryError
from storykit.script import parse_script


def words(n):
    return " ".join(["word"] * n) + "."


def draft(n, sources=None):
    return {"script": f"# T\n\n{words(n)}\n",
            "sources": sources if sources is not None else
            [{"chapter": "", "claim": "c", "url": "https://x.org/a", "title": "A"}]}


def story(minutes=1, **kw):
    return Story(title="T", minutes=minutes, **kw)


def test_target_words():
    assert WORDS_PER_MINUTE == 150
    assert target_words(story(2)) == 300
    assert target_words(story(1.5)) == 225


def test_check_draft_ok():
    parsed, problems = check_draft(draft(150), story(1))
    assert problems == [] and parsed.speech_words() == 150


def test_check_draft_length():
    _, low = check_draft(draft(100), story(1))
    _, high = check_draft(draft(200), story(1))
    assert low and "100" in low[0] and "150" in low[0]
    assert high and "200" in high[0]
    assert check_draft(draft(113), story(1))[1] == []
    assert check_draft(draft(187), story(1))[1] == []


def test_check_draft_parse_problem_with_line():
    raw = {"script": "# T\n\nHello there.\n\n[1452]\n", "sources": []}
    parsed, problems = check_draft(raw, story(1))
    assert parsed is None
    assert any("line 5" in p for p in problems)


def test_check_draft_bad_url():
    _, problems = check_draft(draft(150, [{"chapter": "", "claim": "c", "url": "ftp://x", "title": "A"}]), story(1))
    assert any("ftp://x" in p for p in problems)


def test_sources_markdown_grouping():
    md = sources_markdown("My Story", [
        {"chapter": "Two", "claim": "b", "url": "https://b", "title": "B"},
        {"chapter": "One", "claim": "a", "url": "https://a", "title": "A"},
        {"chapter": "Two", "claim": "c", "url": "https://c", "title": "C"},
        {"chapter": "", "claim": "d", "url": "https://d", "title": "D"},
    ])
    assert md.startswith("# Sources — My Story\n\n")
    assert md.index("## Two") < md.index("## One") < md.index("## General")
    assert "- b — [B](https://b)" in md and "- c — [C](https://c)" in md
    assert md.count("## Two") == 1


class Scripted:
    name = "scripted"

    def __init__(self, *drafts):
        self.drafts = list(drafts)
        self.seen = []

    def write(self, brief, story, problems):
        self.seen.append(problems)
        return self.drafts.pop(0)


def project(make_story, brief="About X", **kw):
    p = make_story(minutes=1, **kw)
    if brief is not None:
        p.brief_path.write_text(brief, encoding="utf-8")
    return p


def test_run_write_retry(make_story):
    p = project(make_story)
    w = Scripted(draft(50), draft(150))
    result = run_write(p, w)
    parsed = result.parsed
    assert len(result.sources) == 1
    assert w.seen[0] is None and w.seen[1]
    assert parsed.speech_words() == 150
    assert p.script_path.read_text().startswith("# T")
    assert "# Sources — T" in p.sources_path.read_text()


def test_run_write_bad_twice(make_story):
    p = project(make_story)
    with pytest.raises(StoryError) as e:
        run_write(p, Scripted(draft(50), draft(60)))
    assert "60" in str(e.value)
    assert not p.script_path.exists() and not p.sources_path.exists()


def test_run_write_existing_refused_and_force(make_story):
    p = project(make_story)
    p.script_path.write_text("old\n")
    with pytest.raises(StoryError, match="--force"):
        run_write(p, Scripted(draft(150)))
    assert p.script_path.read_text() == "old\n"
    run_write(p, Scripted(draft(150)), force=True)
    assert (p.root / "script.prev.md").read_text() == "old\n"
    assert p.script_path.read_text().startswith("# T")


def test_run_write_no_brief(make_story):
    p = project(make_story, brief=None)
    with pytest.raises(StoryError, match="no brief.md — this story was made from a script; edit script.md instead"):
        run_write(p, Scripted(draft(150)))


class StubRunner:
    def __init__(self):
        self.calls = []
        self.stats = None

    def ask(self, prompt, schema, system, call, tools=("Read",)):
        self.calls.append((prompt, schema, system, call, tools))
        return {"script": "x", "sources": []}


def test_claude_writer_prompt():
    r = StubRunner()
    out = ClaudeWriter(r).write("The fall of Constantinople", story(2, aspect="9:16"), ["too short"])
    assert out == {"script": "x", "sources": []}
    prompt, schema, system, call, tools = r.calls[0]
    assert tools == ("Read", "WebSearch", "WebFetch")
    assert schema is WRITE_SCHEMA and system == WRITE_SYSTEM
    assert (call.kind, call.shot_id, call.take_id) == ("write", "-", "-")
    assert "The fall of Constantinople" in prompt and "300" in prompt and "9:16" in prompt
    assert "too short" in prompt


class ScriptRunner(StubRunner):
    def ask(self, prompt, schema, system, call, tools=("Read",)):
        super().ask(prompt, schema, system, call, tools)
        return {"script": f"# T\n\nSCRIPT-{len(self.calls)}.\n", "sources": []}


def test_claude_writer_retry_includes_previous_script():
    r = ScriptRunner()
    w = ClaudeWriter(r)
    w.write("b", story(1), None)
    assert "PROBLEMS" not in r.calls[0][0] and "SCRIPT-1" not in r.calls[0][0]
    w.write("b", story(1), ["too short"])
    assert "SCRIPT-1" in r.calls[1][0] and "too short" in r.calls[1][0]
    w.write("other brief", story(1), None)
    assert "SCRIPT-" not in r.calls[2][0]


BAD_SOURCES = [
    [{"chapter": "", "url": "https://x", "title": "A"}],
    [{"chapter": "", "claim": "c", "url": "https://x"}],
    [{"chapter": "", "claim": " ", "url": "https://x", "title": "A"}],
    [{"chapter": None, "claim": "c", "url": "https://x", "title": "A"}],
    [{"chapter": "", "claim": "c", "title": "A"}],
    ["nope"],
]


@pytest.mark.parametrize("srcs", BAD_SOURCES)
def test_bad_source_shapes_are_problems(srcs, make_story):
    _, problems = check_draft(draft(150, srcs), story(1))
    assert problems and "source 1" in problems[0]
    p = project(make_story)
    with pytest.raises(StoryError):
        run_write(p, Scripted(draft(150, srcs), draft(150, srcs)))
    assert not p.script_path.exists() and not p.sources_path.exists()


def test_force_keeps_old_sources(make_story):
    p = project(make_story)
    run_write(p, Scripted(draft(150)))
    old = p.sources_path.read_text()
    run_write(p, Scripted(draft(150, [{"chapter": "", "claim": "new", "url": "https://n", "title": "N"}])),
              force=True)
    assert (p.root / "sources.prev.md").read_text() == old
    assert "new" in p.sources_path.read_text()


def test_write_system_teaches_markup():
    for s in ("# Title", "## ", "[1452", "> **", "capitals", "search the web", "structured output", "9:16", "hook", "ALL-CAPS"):
        assert s in WRITE_SYSTEM


@pytest.mark.parametrize("minutes", [1.5, 8])
def test_fake_writer_passes_check(minutes):
    s = story(minutes)
    raw = FakeWriter().write("brief", s, None)
    parsed, problems = check_draft(raw, s)
    assert problems == []
    assert abs(parsed.speech_words() - target_words(s)) <= 0.05 * target_words(s)
    kinds = [u.kind for u in parsed.units]
    assert kinds.count("chapter") == 2 and "overlay" in kinds and "term" in kinds
    assert parsed.title.subtitle
    assert any(u.speaker not in ("narrator",) for u in parsed.units if u.kind == "speech")
    assert len(raw["sources"]) == 2


def test_check_draft_needs_a_source():
    parsed, problems = check_draft(draft(150, []), story(1))
    assert parsed is None and "the draft lists no sources" in problems
    _, problems = check_draft({"script": draft(150)["script"]}, story(1))
    assert "sources must be a list" in problems and "the draft lists no sources" not in problems


class SearchCountingRunner(ScriptRunner):
    """Adds `searches` web searches to its stats per call, one entry per call."""

    def __init__(self, *searches):
        super().__init__()
        self.searches = list(searches)
        self.stats = RunnerStats()

    def ask(self, prompt, schema, system, call, tools=("Read",)):
        self.stats.web_searches += self.searches.pop(0)
        return super().ask(prompt, schema, system, call, tools)


def test_claude_writer_reports_its_searches():
    w = ClaudeWriter(SearchCountingRunner(0, 4))
    w.write("b", story(1), None)
    assert w.last_searches == 0
    w.write("b", story(1), ["x"])
    assert w.last_searches == 4
    assert ClaudeWriter(StubRunner()).last_searches is None  # a runner without stats: unknown


class Unsearched(Scripted):
    def __init__(self, searches, *drafts):
        super().__init__(*drafts)
        self.searches = list(searches)
        self.last_searches = None

    def write(self, brief, story, problems):
        self.last_searches = self.searches.pop(0)
        return super().write(brief, story, problems)


def test_run_write_retries_a_draft_written_without_searching(make_story):
    p = project(make_story)
    w = Unsearched([0, 3], draft(150), draft(150))
    run_write(p, w)
    assert w.seen[0] is None and any("search" in problem for problem in w.seen[1])


def test_run_write_refuses_when_it_never_searches(make_story):
    p = project(make_story)
    with pytest.raises(StoryError, match="search"):
        run_write(p, Unsearched([0, 0], draft(150), draft(150)))
    assert not p.script_path.exists() and not p.sources_path.exists()


def test_write_system_requires_searching():
    assert "WebSearch" in WRITE_SYSTEM and "rejected" in WRITE_SYSTEM
