import pytest

from filmkit.backends import BackendError
from filmkit.backends.comfy import ComfyBackend
from filmkit.backends.fake import FakeBackend
from storykit.brain.image_check import FakeImageChecker, ImageVerdict
from storykit.images import (UNREACHABLE, base_prompt, best_take, cast_refs, draw_beat, fresh_takes,
                             image_problems, inputs_hash, pick_image, run_images)
from storykit.models import (Beat, CastEntry, ImageProblem, ImageTake, Line, Storyboard)
from storykit.project import StoryError

from .conftest import png


def _take(tid, verdict="unchecked", blockers=0, minors=0):
    probs = [ImageProblem(severity="blocker", what="b")] * blockers + [ImageProblem(severity="minor", what="m")] * minors
    return ImageTake(take_id=tid, beat="b001", prompt="p", negative="n", seed=1, template="t", width=1, height=1,
                     inputs_hash="h", verdict=verdict, problems=probs, created="x", file=f"{tid}.png")


@pytest.fixture
def proj(make_story):
    p = make_story(style="ink wash", images={"takes_per_beat": 3})
    p.write_cast_if_absent("tom", CastEntry(kind="character", name="Old Tom", description="grey"))
    p.write_cast_if_absent("fort", CastEntry(kind="place", name="The Fort"))
    p.write_cast_if_absent("narrator", CastEntry(kind="voice", name="Narrator"))
    for cid in ("tom", "fort"):
        p.set_cast_sheet(cid, "s001")
        png(p.sheet_path(cid), color=(10, 20, 30) if cid == "tom" else (200, 100, 50))
    beats = [
        Beat(id="b001", kind="image", picture="Tom walks", cast=["tom", "fort"], lines=[Line(speaker="narrator", text="Hi.")]),
        Beat(id="b002", kind="image", picture="The gate", cast=[], hold=2.0),
        Beat(id="b003", kind="card", card={"type": "chapter", "title": "Two"}),
    ]
    p.save_storyboard(Storyboard(script_hash="h", beats=beats))
    return p


def beat(p, bid="b001"):
    return next(b for b in p.storyboard().beats if b.id == bid)


def takes(p, bid="b001"):
    return p.records(p.beat_images_dir(bid), ImageTake)


def test_base_prompt(proj):
    cast, story = proj.cast(), proj.story
    b0 = Beat(id="b009", kind="image", picture="A gate", hold=1.0)
    assert base_prompt(story, b0, cast) == "ink wash. A gate."
    b1 = Beat(id="b009", kind="image", picture="A gate", cast=["tom"], hold=1.0)
    assert base_prompt(story, b1, cast) == "ink wash. A gate. Old Tom appears as in reference image 1."
    b3 = Beat(id="b009", kind="image", picture="A gate", cast=["fort", "tom", "narrator"], hold=1.0)
    assert base_prompt(story, b3, cast) == ("ink wash. A gate. The setting is The Fort, as in reference image 1."
                                            " Old Tom appears as in reference image 2.")
    assert base_prompt(story.model_copy(update={"style": " "}), b0, cast) == "A gate."


def test_base_prompt_never_doubles_punctuation(proj):
    cast = proj.cast()
    story = proj.story.model_copy(update={"style": "ink wash."})
    b = Beat(id="b009", kind="image", picture="Is that a gate?", cast=["tom"], hold=1.0)
    assert base_prompt(story, b, cast) == "ink wash. Is that a gate? Old Tom appears as in reference image 1."


def test_inputs_hash_sensitivity(proj):
    story, b = proj.story, beat(proj)
    refs = [p for _, p in cast_refs(proj, b)]
    prompt = base_prompt(story, b, proj.cast())
    h = inputs_hash(story, b, prompt, refs)
    assert h == inputs_hash(story, b, prompt, refs)
    assert h != inputs_hash(story, b, prompt + "!", refs)
    assert h != inputs_hash(story, b, prompt, refs[::-1])
    assert h != inputs_hash(story.model_copy(update={"aspect": "9:16"}), b, prompt, refs)
    assert h != inputs_hash(story.model_copy(update={"images": story.images.model_copy(update={"template": "x"})}),
                            b, prompt, refs)
    png(refs[0], color=(1, 2, 3))
    assert h != inputs_hash(story, b, prompt, refs)


def test_best_take_order():
    assert best_take([]) is None
    assert best_take([_take("i001", "fail", 1), _take("i002", "pass"), _take("i003", "pass")]).take_id == "i002"
    assert best_take([_take("i001", "fail", 1), _take("i002", "unchecked")]).take_id == "i002"
    assert best_take([_take("i001", "fail", 2), _take("i002", "fail", 1, 3), _take("i003", "fail", 1, 1)]).take_id == "i003"
    assert best_take([_take("i002", "fail", 1), _take("i001", "fail", 1)]).take_id == "i001"


def test_pass_first_time(proj):
    out = draw_beat(proj, FakeBackend(), FakeImageChecker(), "b001")
    assert (out.flag, out.picked, out.takes_made) == ("ok", "i001", 1)
    assert beat(proj).image == "i001"
    t = takes(proj)[0]
    assert t.verdict == "pass" and len(t.refs) == 2 and (t.width, t.height) == proj.story.draw_size()
    assert (proj.beat_images_dir("b001") / "i001.png").is_file()


def test_fail_then_pass_uses_rewrite(proj):
    backend = FakeBackend()
    out = draw_beat(proj, backend, FakeImageChecker({"b001"}), "b001")
    assert (out.flag, out.picked, out.takes_made) == ("ok", "i002", 2)
    t1, t2 = takes(proj)
    assert t1.verdict == "fail" and t2.verdict == "pass"
    assert t2.prompt == t1.prompt + " (revised)" and t2.revision_of == "i001"
    assert t2.inputs_hash == t1.inputs_hash
    assert backend.calls[1].prompt == t2.prompt


class AlwaysFail:
    name = "f"

    def check(self, story, beat, image, sheets, prompt_used):
        return ImageVerdict("fail", [ImageProblem(severity="blocker", what="bad")], prompt_used + "+", "r")


def test_budget_exhausted_needs_you(proj):
    out = draw_beat(proj, FakeBackend(), AlwaysFail(), "b001")
    assert (out.flag, out.takes_made) == ("needs_you", 3) and out.picked == "i001"
    assert "bad" in out.note
    again = draw_beat(proj, FakeBackend(), AlwaysFail(), "b001")
    assert (again.flag, again.takes_made) == ("skipped", 0)
    assert len(takes(proj)) == 3


def test_all_generations_fail(proj):
    out = draw_beat(proj, FakeBackend(fail_stems={"i001", "i002", "i003"}), FakeImageChecker(), "b001")
    assert (out.flag, out.takes_made, out.picked) == ("failed", 3, None)
    ts = takes(proj)
    assert all(t.outcome == "failed" and t.file is None and t.verdict == "unchecked" and t.error for t in ts)
    assert beat(proj).image is None


def test_rerun_skipped_and_stale_edit(proj):
    b = FakeBackend()
    draw_beat(proj, b, FakeImageChecker(), "b001")
    out = draw_beat(proj, b, FakeImageChecker(), "b001")
    assert (out.flag, out.takes_made) == ("skipped", 0) and len(b.calls) == 1
    proj.update_beat("b001", lambda x: setattr(x, "picture", "Tom runs"))
    out = draw_beat(proj, b, FakeImageChecker(), "b001")
    assert (out.flag, out.picked, out.takes_made) == ("ok", "i002", 1)
    assert fresh_takes(proj, beat(proj), takes(proj)[1].inputs_hash) == [takes(proj)[1]]


def test_force_new_exactly_one(proj):
    b = FakeBackend()
    draw_beat(proj, b, FakeImageChecker(), "b001")
    out = draw_beat(proj, b, FakeImageChecker(), "b001", force_new=True)
    assert (out.flag, out.picked, out.takes_made) == ("ok", "i002", 1) and beat(proj).image == "i002"
    out = draw_beat(proj, b, AlwaysFail(), "b001", force_new=True)
    assert (out.flag, out.takes_made, out.picked) == ("needs_you", 1, "i002") and beat(proj).image == "i002"
    assert len(takes(proj)) == 3


def test_no_checker_unchecked(proj):
    out = draw_beat(proj, FakeBackend(), None, "b001")
    assert (out.flag, out.picked) == ("ok", "i001") and takes(proj)[0].verdict == "unchecked"
    assert draw_beat(proj, FakeBackend(), None, "b001").flag == "skipped"


class Interrupting(FakeBackend):
    def generate_image(self, job):
        if len(self.calls) == 1:
            self.calls.append(job)
            raise KeyboardInterrupt
        return super().generate_image(job)


def test_interrupted_run_continues(proj):
    b = Interrupting()
    with pytest.raises(KeyboardInterrupt):
        run_images(proj, b, FakeImageChecker())
    assert [t.take_id for t in takes(proj)] == ["i001"] and takes(proj, "b002") == []
    outs = run_images(proj, FakeBackend(), FakeImageChecker())
    assert [o.flag for o in outs] == ["skipped", "ok"]
    assert beat(proj, "b002").image == "i001"


class Unreachable(FakeBackend):
    def generate_image(self, job):
        raise BackendError(UNREACHABLE + " at http://x")


def test_unreachable_stops_run(proj):
    with pytest.raises(BackendError):
        run_images(proj, Unreachable(), FakeImageChecker())
    assert takes(proj) == [] and takes(proj, "b002") == []


def test_run_images_selection(proj):
    outs = run_images(proj, FakeBackend(), None, ["b002"])
    assert [o.beat_id for o in outs] == ["b002"]
    with pytest.raises(StoryError):
        run_images(proj, FakeBackend(), None, ["b099"])
    assert [o.beat_id for o in run_images(proj, FakeBackend(), None)] == ["b001", "b002"]


def test_pick_image(proj):
    draw_beat(proj, FakeBackend(fail_stems={"i001"}), None, "b001", budget=2)
    assert beat(proj).image == "i002"
    with pytest.raises(StoryError):
        pick_image(proj, "b001", "i001")
    with pytest.raises(StoryError):
        pick_image(proj, "b001", "i009")
    draw_beat(proj, FakeBackend(), None, "b001", force_new=True)
    pick_image(proj, "b001", "i002")
    assert beat(proj).image == "i002"


class FakeClient:
    def __init__(self, stats):
        self.stats = stats

    def system_stats(self):
        if isinstance(self.stats, Exception):
            raise self.stats
        return self.stats


def _comfy(stats):
    b = ComfyBackend(FakeClient(stats), [])
    b.check = lambda templates: []
    return b


def test_image_problems(proj, make_story):
    msgs = image_problems(proj, FakeBackend(), proj.story)
    assert msgs == []
    png_missing = proj.sheet_path("fort")
    png_missing.unlink()
    assert any(m.startswith("fort:") for m in image_problems(proj, FakeBackend(), proj.story))
    png(png_missing)
    assert any("0.6.0" in m for m in image_problems(proj, _comfy({"system": {"comfyui_version": "0.5.3"}}), proj.story))
    assert image_problems(proj, _comfy({"system": {"comfyui_version": "0.36.0"}}), proj.story) == []
    assert image_problems(proj, _comfy({"system": {"comfyui_version": "weird"}}), proj.story) == []
    from filmkit.comfy.client import ComfyError
    assert image_problems(proj, _comfy(ComfyError("ComfyUI is not reachable at x")), proj.story) == [
        "ComfyUI is not reachable at x"]


def test_manual_pick_of_needs_you_take_survives_rerun(proj):
    draw_beat(proj, FakeBackend(), AlwaysFail(), "b001")
    pick_image(proj, "b001", "i003")
    out = draw_beat(proj, FakeBackend(), AlwaysFail(), "b001")
    assert (out.flag, out.takes_made, out.picked) == ("skipped", 0, "i003")
    assert beat(proj).image == "i003" and len(takes(proj)) == 3


def test_checker_error_leaves_unchecked_record(proj):
    from filmkit.brain import BrainError

    class Boom:
        name = "b"

        def check(self, *a):
            raise BrainError("failed", "boom")

    with pytest.raises(BrainError):
        draw_beat(proj, FakeBackend(), Boom(), "b001")
    ts = takes(proj)
    assert len(ts) == 1 and ts[0].verdict == "unchecked" and ts[0].problems == [] and ts[0].file == "i001.png"


def test_blank_rewrite_falls_back_without_revision(proj):
    class Blank:
        name = "b"
        n = 0

        def check(self, story, beat, image, sheets, prompt_used):
            self.n += 1
            if self.n == 1:
                return ImageVerdict("fail", [ImageProblem(severity="blocker", what="x")], "  ", "why")
            return ImageVerdict("pass", [], "", "")

    b = FakeBackend()
    draw_beat(proj, b, Blank(), "b001")
    t1, t2 = takes(proj)
    assert t2.prompt == t1.prompt and t2.revision_of is None and t2.rationale == ""


class AlwaysBroken(FakeBackend):
    def generate_image(self, job):
        self.calls.append(job)
        raise BackendError("comfy job failed")


def test_failed_takes_do_not_exhaust_the_budget(proj):
    out = draw_beat(proj, AlwaysBroken(), FakeImageChecker(), "b001")
    assert (out.flag, out.takes_made, out.picked) == ("failed", 3, None)
    again = draw_beat(proj, FakeBackend(), FakeImageChecker(), "b001")
    assert (again.flag, again.takes_made, again.picked) == ("ok", 1, "i004")
    assert beat(proj).image == "i004"


def test_failed_attempts_bounded_per_run(proj):
    b = AlwaysBroken()
    assert draw_beat(proj, b, FakeImageChecker(), "b001").takes_made == 3
    assert draw_beat(proj, b, FakeImageChecker(), "b001").takes_made == 3
    assert len(b.calls) == 6 and len(takes(proj)) == 6


def test_ok_takes_across_runs_fill_the_budget(proj):
    draw_beat(proj, FakeBackend(fail_stems={"i001"}), AlwaysFail(), "b001")
    assert [t.outcome for t in takes(proj)] == ["failed", "ok", "ok"]
    proj.update_beat("b001", lambda x: setattr(x, "image", None))
    b = FakeBackend()
    out = draw_beat(proj, b, AlwaysFail(), "b001")  # 2 fresh ok takes of 3: one more attempt
    assert out.takes_made == 1 and len(b.calls) == 1 and out.flag == "needs_you"
    proj.update_beat("b001", lambda x: setattr(x, "image", None))
    out = draw_beat(proj, b, AlwaysFail(), "b001")
    assert out.takes_made == 0 and len(b.calls) == 1 and out.picked is not None


def test_take_stores_move_fix(proj):
    class Cropped:
        name = "cropped"

        def check(self, story, beat, image, sheets, prompt_used):
            return ImageVerdict("fail", [ImageProblem(severity="blocker", what="cropped")], "", "r",
                                move_fix="still")

    draw_beat(proj, FakeBackend(), Cropped(), "b001")
    assert all(t.move_fix == "still" for t in takes(proj))
    draw_beat(proj, FakeBackend(), FakeImageChecker(), "b002")
    assert takes(proj, "b002")[0].move_fix == ""
