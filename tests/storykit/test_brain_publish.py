# tests/storykit/test_brain_publish.py
import pytest
from typer.testing import CliRunner

from storykit.brain.publish import FakePublisher, candidates, draft_publish, publish_brief
from storykit.cli import app
from storykit.project import StoryError, StoryProject
from storykit.publish.model import DEFAULT_CREDITS
from storykit.script import script_hash
from storykit.timeline import build_timeline


@pytest.fixture
def drawn(voiced):
    r = CliRunner().invoke(app, ["images", "-p", str(voiced)])
    assert r.exit_code == 0, r.output
    return StoryProject.load(voiced)


def test_fake_draft_is_valid(drawn):
    pub = FakePublisher()
    plan = draft_publish(drawn, pub)
    assert pub.calls == 1 and plan.title and plan.credits == DEFAULT_CREDITS
    assert plan.drafted_from == script_hash(drawn.script_path.read_text(encoding="utf-8"))
    images = {b.id for b in drawn.storyboard().beats if b.kind == "image"}
    assert 1 <= len(plan.thumbnails) <= 3 and {t.beat for t in plan.thumbnails} <= images


def test_brief_lists_chapters_narration_and_picture_paths(drawn):
    tl = build_timeline(drawn)
    brief = publish_brief(drawn, tl)
    assert "Chapters:" in brief and "One" in brief and "Two" in brief
    assert "The fortress rose." in brief
    first = next(pb for pb in tl.beats if pb.beat.kind == "image")
    assert f"{first.beat.id} |" in brief and str(first.image.relative_to(drawn.root)) in brief


def test_brief_gives_each_chapter_its_opening_line_and_the_picture_count(drawn):
    brief = publish_brief(drawn, build_timeline(drawn))
    assert "- One — opens: The fortress rose.\n" in brief and "- Two — opens: The river ran red." in brief
    assert "Thumbnails: pick 2 different pictures from the candidates." in brief      # the story has two pictures


def test_a_two_picture_story_needs_exactly_two_thumbnails(drawn):
    reply = FakePublisher().draft(publish_brief(drawn, build_timeline(drawn)), None)
    assert len(reply["thumbnails"]) == 2
    one = dict(reply, thumbnails=reply["thumbnails"][:1])
    pub = Scripted(one)
    plan = draft_publish(drawn, pub)
    assert len(plan.thumbnails) == 2
    assert "give exactly 2 thumbnails, each a different picture" in pub.problems_seen[1]


def test_candidates_spread_and_cap(drawn):
    tl = build_timeline(drawn)
    assert all(pb.beat.kind == "image" and pb.image for pb in candidates(tl))
    assert len(candidates(tl, limit=1)) == 1


class Scripted(FakePublisher):
    """Returns the given replies in turn (then the fake's own)."""

    def __init__(self, *replies):
        super().__init__()
        self.replies = list(replies)
        self.problems_seen = []

    def draft(self, brief, problems):
        self.problems_seen.append(problems)
        return self.replies.pop(0) if self.replies else super().draft(brief, problems)


def bad_reply(drawn):
    beat = next(b.id for b in drawn.storyboard().beats if b.kind == "image")
    return {"title": "x" * 120, "alternates": [], "description": "d", "tags": ["a"], "hashtags": ["#Ok", "has space"],
            "thumbnails": [{"beat": "b999", "hook": "Nope", "side": "left"},
                           {"beat": beat, "hook": "Fine two", "side": "left"}]}


def test_bad_reply_gets_one_retry_with_problems(drawn):
    pub = Scripted(bad_reply(drawn))
    plan = draft_publish(drawn, pub)
    assert plan.title and pub.problems_seen[0] is None
    problems = "\n".join(pub.problems_seen[1])
    assert "title" in problems and "b999" in problems and "hashtags" in problems


def test_two_bad_replies_raise_and_write_nothing(drawn):
    with pytest.raises(StoryError, match="broke these rules"):
        draft_publish(drawn, Scripted(bad_reply(drawn), bad_reply(drawn)))
    assert not (drawn.root / "publish.yaml").exists()


def test_hashtags_lose_a_leading_hash_and_tags_are_deduplicated(drawn):
    reply = FakePublisher().draft(publish_brief(drawn, build_timeline(drawn)), None)
    reply["hashtags"] = ["#History"]
    reply["tags"] = ["Cold War", "cold war", "history"]
    plan = draft_publish(drawn, Scripted(reply))
    assert plan.hashtags == ["History"] and plan.tags == ["Cold War", "history"]
