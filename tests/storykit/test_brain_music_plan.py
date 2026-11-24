import pytest

from filmkit.brain import BrainError
from storykit.brain.music_plan import (MUSIC_PLAN_SCHEMA, MUSIC_PLAN_SYSTEM, ClaudeMusicPlanner,
                                       FakeMusicPlanner, chapter_texts)
from storykit.models import Story
from storykit.music.plan import KEYS, voiced_spans


CHAPTERS = [("c01", "The Walls", "The fortress rose."), ("c02", "The Fall", "Then it fell.")]


class StubRunner:
    def __init__(self, reply):
        self.reply, self.calls, self.stats = reply, [], None

    def ask(self, prompt, schema, system, call):
        self.calls.append((prompt, schema, system, call))
        return self.reply


def good(id, **kw):
    return {"id": id, "tags": "calm piano", "bpm": 70, "key": "A minor", **kw}


def test_prompt_schema_and_result():
    r = StubRunner({"cues": [good("c01"), good("c02", key="C major")]})
    story = Story(title="The Fall", style="ink wash")
    plan = ClaudeMusicPlanner(r).plan(story, CHAPTERS)
    prompt, schema, system, call = r.calls[0]
    assert schema is MUSIC_PLAN_SCHEMA and system == MUSIC_PLAN_SYSTEM
    assert (call.kind, call.shot_id, call.take_id) == ("music_plan", "-", "-")
    for cid, title, text in CHAPTERS:
        assert cid in prompt and title in prompt and text in prompt
    assert "The Fall" in prompt and "ink wash" in prompt and "Aspect: 16:9" in prompt
    vertical = StubRunner({"cues": [good("c01"), good("c02")]})
    ClaudeMusicPlanner(vertical).plan(Story(title="t", aspect="9:16"), CHAPTERS)
    assert "Aspect: 9:16 (a vertical short)" in vertical.calls[0][0]
    assert [(c.id, c.chapter, c.key) for c in plan.cues] == [("c01", "The Walls", "A minor"),
                                                              ("c02", "The Fall", "C major")]
    assert schema["properties"]["cues"]["items"]["properties"]["key"]["enum"] == list(KEYS)
    assert schema["properties"]["cues"]["items"]["additionalProperties"] is False


def test_unknown_ids_dropped_and_missing_raises():
    plan = ClaudeMusicPlanner(StubRunner({"cues": [good("c01"), good("c02"), good("c09")]})).plan(Story(title="t"), CHAPTERS)
    assert [c.id for c in plan.cues] == ["c01", "c02"]
    with pytest.raises(BrainError) as e:
        ClaudeMusicPlanner(StubRunner({"cues": [good("c01")]})).plan(Story(title="t"), CHAPTERS)
    assert e.value.kind == "invalid_reply" and "c02" in e.value.message


def test_fake_planner():
    plan = FakeMusicPlanner().plan(Story(title="t"), CHAPTERS)
    assert [(c.id, c.bpm, c.key) for c in plan.cues] == [("c01", 80, "D minor"), ("c02", 80, "D minor")]
    assert all("piano and strings" in c.tags for c in plan.cues)


def test_chapter_texts(voiced):
    from storykit.project import StoryProject
    p = StoryProject.load(voiced)
    spans = voiced_spans(p)
    out = chapter_texts(p, spans)
    assert [o[0] for o in out] == ["c01", "c02"]
    assert out[0][1] == "One" and out[1][1] == "Two"
    assert "fortress rose" in out[0][2] and "fortress" not in out[1][2] and "river" in out[1][2]
    # truncation to 60 words
    board = p.storyboard()
    beat = next(b for b in board.beats if b.lines)
    beat.lines[0].text = " ".join(f"w{i}" for i in range(100))
    p.save_storyboard(board)
    assert len(chapter_texts(p, spans)[0][2].split()) == 60


def test_plan_missing_adds_cues_only_for_new_chapters(make_story):
    from storykit.brain.music_plan import FakeMusicPlanner, plan_missing
    from storykit.music.plan import CueSpan, MusicCue, MusicPlan, load_plan, save_plan
    p = make_story()
    save_plan(p, MusicPlan(cues=[MusicCue(id="c01", chapter="One", tags="mine", bpm=90, key="C major")]))
    spans = [CueSpan("c01", "One", 0, 10), CueSpan("c02", "Two", 10, 20)]
    import storykit.brain.music_plan as mp
    mp_chapter_texts = mp.chapter_texts
    mp.chapter_texts = lambda project, s: [(x.id, x.chapter, "words") for x in s]
    try:
        assert plan_missing(p, FakeMusicPlanner(), spans) == ["c02"]
        assert plan_missing(p, FakeMusicPlanner(), spans) == []
    finally:
        mp.chapter_texts = mp_chapter_texts
    cues = load_plan(p).cues
    assert [(c.id, c.tags) for c in cues][0] == ("c01", "mine") and [c.id for c in cues] == ["c01", "c02"]


def test_plan_missing_refuses_when_music_yaml_changed_while_planning(make_story, monkeypatch):
    from storykit.brain import music_plan as mp
    from storykit.music.plan import CueSpan, MusicCue, MusicPlan, load_plan, save_plan
    from storykit.project import StoryError
    p = make_story()
    save_plan(p, MusicPlan(cues=[MusicCue(id="c01", chapter="One", tags="mine", bpm=90, key="C major")]))
    monkeypatch.setattr(mp, "chapter_texts", lambda project, s: [(x.id, x.chapter, "words") for x in s])

    class Editing(FakeMusicPlanner):
        """The user edits a cue in the studio while the brain is thinking."""

        def plan(self, story, chapters):
            save_plan(p, MusicPlan(cues=[MusicCue(id="c01", chapter="One", tags="edited", bpm=90, key="C major")]))
            return super().plan(story, chapters)
    spans = [CueSpan("c01", "One", 0, 10), CueSpan("c02", "Two", 10, 20)]
    with pytest.raises(StoryError, match="music.yaml changed while planning — run it again"):
        mp.plan_missing(p, Editing(), spans)
    assert [(c.id, c.tags) for c in load_plan(p).cues] == [("c01", "edited")]
