import pytest
import yaml

from filmkit.editcore import EditConflict, EditInvalid
from storykit.project import StoryError
from storykit.publish.model import (EDIT_PATHS, PublishPlan, ThumbPick, edit_publish, hook_problem, load_publish,
                                    plan_problems, publish_path, save_publish, tags_length, tags_text)


def plan(**kw):
    base = dict(title="The Cold War", alternates=["A", "B"], description="Hook.", tags=["cold war", "history"],
                hashtags=["ColdWar"], credits="Made with AI tools.", drafted_from="h",
                thumbnails=[ThumbPick(beat="b002", hook="A war with no battles"),
                            ThumbPick(beat="b005", hook="Thirteen days", side="right"),
                            ThumbPick(beat="b009", hook="The wall falls")])
    base.update(kw)
    return PublishPlan(**base)


def test_save_and_load_round_trip_keeps_prev(make_story):
    p = make_story()
    assert load_publish(p) is None
    save_publish(p, plan())
    save_publish(p, plan(title="Second"), keep_prev=True)
    assert load_publish(p).title == "Second"
    assert yaml.safe_load((p.root / "publish.prev.yaml").read_text())["title"] == "The Cold War"


def test_broken_file_is_a_story_error(make_story):
    p = make_story()
    publish_path(p).write_text("title: [\n")
    with pytest.raises(StoryError, match="publish.yaml"):
        load_publish(p)


def test_hook_problem():
    assert hook_problem("Thirteen days") is None
    assert "2–5 words" in hook_problem("Days")
    assert "2–5 words" in hook_problem("one two three four five six")
    assert "28 characters" in hook_problem("Extraordinarily unbelievable circumstances")


@pytest.mark.parametrize("change,field", [
    (dict(title=""), "title"),
    (dict(title="x" * 101), "title"),
    (dict(title="a <b>"), "title"),
    (dict(alternates=["a", "b", "c"]), "alternates"),
    (dict(alternates=["ok", "x" * 101]), "alternates.2"),
    (dict(description="a > b"), "description"),
    (dict(tags=["t" * 300, "u" * 300]), "tags"),
    (dict(tags=["ok", " "]), "tags"),
    (dict(hashtags=["a", "b", "c", "d"]), "hashtags"),
    (dict(hashtags=["Cold War"]), "hashtags"),
    (dict(hashtags=["#Cold"]), "hashtags"),
    (dict(hashtags=["<b>"]), "hashtags"),
    (dict(tags=["ok", "a <b>"]), "tags"),
    (dict(credits="Made by <me>"), "credits"),
])
def test_plan_problems_each_limit(change, field):
    assert field in plan_problems(plan(**change))
    assert plan_problems(plan()) == {}


def test_thumbnail_rules():
    t = plan().thumbnails
    assert "thumbnails" in plan_problems(plan(thumbnails=[]))
    assert "thumbnails" in plan_problems(plan(thumbnails=t + [ThumbPick(beat="b011", hook="One more time")]))
    assert "thumbnails" in plan_problems(plan(thumbnails=[t[0], t[0].model_copy()]))       # same picture twice
    assert plan_problems(plan(thumbnails=t[:1])) == {}                                       # ruling R2
    assert "thumbnails.2.hook" in plan_problems(plan(thumbnails=[t[0], t[1].model_copy(update={"hook": "Days"})]))


def test_assembled_description_limit():
    assert "description" in plan_problems(plan(), description_text="x" * 5001)
    assert plan_problems(plan(), description_text="x" * 5000) == {}


def test_brackets_in_the_assembled_description():
    # a chapter or source title brings a bracket in: the description is named
    got = plan_problems(plan(), description_text="Hook.\n\nChapters\n0:00 A <secret>\n")
    assert set(got) == {"description"} and "chapter title or a source" in got["description"]
    # brackets in the credits are named there, not on the description they end up in
    got = plan_problems(plan(credits="By <me>"), description_text="Hook.\n\nBy <me>\n")
    assert set(got) == {"credits"}


def test_tags_count_the_quotes_around_tags_with_spaces():
    assert tags_length(["cold war", "history"]) == len("cold war, history") + 2
    tags = ["ab cd"] * 71 + ["x"]                       # 498 characters joined, 640 with the quotes
    assert len(tags_text(tags)) <= 500 and "tags" in plan_problems(plan(tags=tags))
    assert plan_problems(plan(tags=["abcd"] * 83)) == {}                    # 83·4 + 82·2 = 496, no spaces


def test_state_helpers():
    t = ThumbPick(beat="b002", hook="Two words")
    t.set_state("cover", frame="f001", status="needs_you", reason="soft", checked="abc")
    assert (t.cover_frame, t.cover_status, t.cover_reason, t.cover_checked) == ("f001", "needs_you", "soft", "abc")
    assert (t.frame_of("thumbnail"), t.status_of("thumbnail")) == (None, "ok")
    assert t.reason_of("cover") == "soft" and t.checked_of("cover") == "abc"


def test_edit_publish(make_story):
    p = make_story()
    save_publish(p, plan())
    changed = edit_publish(p, {"title": "New", "thumbnails.2.hook": "Thirteen long days", "tags": ["a", "b"]},
                           {"title": "The Cold War", "thumbnails.2.hook": "Thirteen days",
                            "tags": ["cold war", "history"]})
    assert set(changed) == {"title", "thumbnails.2.hook", "tags"}
    got = load_publish(p)
    assert (got.title, got.thumbnails[1].hook, got.tags) == ("New", "Thirteen long days", ["a", "b"])
    with pytest.raises(EditConflict):
        edit_publish(p, {"title": "X"}, {"title": "stale"})
    with pytest.raises(EditInvalid) as e:
        edit_publish(p, {"title": "x" * 101}, {"title": "New"})
    assert "title" in e.value.fields
    with pytest.raises(EditInvalid) as e:
        edit_publish(p, {"description": "long"}, {"description": "Hook."}, assembled=lambda pl: "y" * 6000)
    assert "description" in e.value.fields
    with pytest.raises(EditInvalid):
        edit_publish(p, {"thumbnails.1.status": "ok"}, {"thumbnails.1.status": "ok"})      # not an edit path
    assert "thumbnails.3.side" in EDIT_PATHS and "drafted_from" not in EDIT_PATHS


def test_edit_without_a_plan(make_story):
    with pytest.raises(StoryError, match="no publish.yaml"):
        edit_publish(make_story(), {"title": "x"}, {"title": "y"})


def test_tags_text():
    assert tags_text(["a", "b c"]) == "a, b c"


def test_new_beat_resets_frames_and_verdicts_but_hook_edit_keeps_them(make_story):
    p = make_story()
    t = ThumbPick(beat="b002", hook="A war with no battles", frame="f001", cover_frame="f002",
                  cover_status="needs_you", cover_reason="soft", checked="abc", cover_checked="def")
    save_publish(p, plan(thumbnails=[t]))
    edit_publish(p, {"thumbnails.1.hook": "Another fine hook"}, {"thumbnails.1.hook": "A war with no battles"})
    got = load_publish(p).thumbnails[0]
    assert (got.frame, got.cover_frame, got.cover_status) == ("f001", "f002", "needs_you")
    edit_publish(p, {"thumbnails.1.beat": "b004"}, {"thumbnails.1.beat": "b002"})
    got = load_publish(p).thumbnails[0]
    assert (got.beat, got.frame, got.cover_frame) == ("b004", None, None)
    assert (got.status, got.cover_status, got.reason, got.cover_reason) == ("ok", "ok", "", "")
    assert (got.checked, got.cover_checked) == ("abc", "def")
