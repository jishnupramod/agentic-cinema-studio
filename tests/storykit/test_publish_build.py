import hashlib

import pytest
from PIL import Image
from typer.testing import CliRunner

from filmkit.backends import BackendError
from filmkit.backends.fake import FakeBackend
from storykit.brain.publish import FakePublisher, draft_publish
from storykit.brain.thumbs import FakeThumbChecker, ThumbVerdict
from storykit.cli import app
from storykit.images import UNREACHABLE
from storykit.project import StoryError, StoryProject
from storykit.publish import build as build_mod
from storykit.publish import gpu
from storykit.publish.build import COMFY_DOWN, assembled_description, build_kit
from storykit.publish.model import edit_publish, load_publish, publish_path, save_publish
from storykit.publish.thumbnail import TooBig
from storykit.stages import kit_is_fresh
from storykit.timeline import build_timeline

from .conftest import png


@pytest.fixture
def ready(voiced):
    r = CliRunner().invoke(app, ["images", "-p", str(voiced)])
    assert r.exit_code == 0, r.output
    p = StoryProject.load(voiced)
    save_publish(p, draft_publish(p, FakePublisher()))
    return p


def kit(p):
    return p.export_dir / "publish"


def files(p):
    return sorted(f.name for f in kit(p).iterdir())


def test_build_writes_the_kit(ready):
    checker = FakeThumbChecker()
    r = build_kit(ready, backend=FakeBackend(), checker=checker)
    n = len(r.plan.thumbnails)
    assert files(ready) == sorted(["description.txt", "kit.md", "tags.txt", "title.txt",
                                   *[f"thumbnail-{i}.jpg" for i in range(1, n + 1)],
                                   *[f"cover-{i}.jpg" for i in range(1, n + 1)]])
    assert (kit(ready) / "title.txt").read_text() == r.plan.title + "\n"
    assert (kit(ready) / "description.txt").read_text() == r.description
    assert r.checked == 2 * n and len(checker.calls) == 1 and r.flagged == []
    saved = load_publish(ready)
    assert all(t.checked and t.cover_checked for t in saved.thumbnails)
    assert assembled_description(ready, saved) == r.description
    assert not (ready.export_dir / ".publish.tmp").exists()
    assert (ready.export_dir / "publish-work" / "check").is_dir()


def test_kit_leads_its_notes_with_a_noncommercial_voice_licence(ready):
    from .test_report import set_picked_engine
    quiet = build_kit(ready, backend=FakeBackend(), checker=FakeThumbChecker())
    assert not any(n.startswith("voices:") for n in quiet.notes)
    set_picked_engine(ready, "omnivoice")
    r = build_kit(ready, backend=FakeBackend(), checker=FakeThumbChecker())
    assert r.notes[0].startswith("voices: OmniVoice")
    assert "voices: OmniVoice" in (kit(ready) / "kit.md").read_text()


def test_kit_is_newer_than_publish_yaml(ready):
    build_kit(ready, backend=FakeBackend(), checker=FakeThumbChecker())
    assert (kit(ready) / "kit.md").stat().st_mtime_ns >= publish_path(ready).stat().st_mtime_ns
    assert kit_is_fresh(ready)


class _EditsMidBuild(FakeThumbChecker):
    """Makes a studio edit to publish.yaml the first time it is asked to look (as a PATCH during a Rebuild job)."""

    def __init__(self, project, set_, expect, **kw):
        super().__init__(**kw)
        self.project, self.set_, self.expect = project, set_, expect

    def check(self, story, items):
        if not self.calls:
            edit_publish(self.project, self.set_, self.expect)
        return super().check(story, items)


def test_an_edit_during_the_build_survives_and_leaves_the_kit_out_of_date(ready):
    plan = load_publish(ready)
    checker = _EditsMidBuild(ready, {"title": "Edited meanwhile", "thumbnails.2.beat": "b999"},
                             {"title": plan.title, "thumbnails.2.beat": plan.thumbnails[1].beat},
                             weak={"thumbnail-2"}, weak_once={"cover-1"})
    r = build_kit(ready, backend=FakeBackend(), checker=checker)
    assert r.plan.title == plan.title                                       # the kit was built from what it read
    saved = load_publish(ready)
    assert saved.title == "Edited meanwhile"
    one, two = saved.thumbnails
    assert one.cover_frame is not None and one.cover_status == "ok" and one.checked and one.cover_checked
    # thumbnail 2 now shows another beat: the build's verdict on the old picture is not carried over
    assert (two.beat, two.frame, two.status, two.reason) == ("b999", None, "ok", "")
    assert not kit_is_fresh(ready)
    assert publish_path(ready).stat().st_mtime_ns > (kit(ready) / "kit.md").stat().st_mtime_ns


def test_rebuild_without_changes_makes_no_brain_call(ready):
    build_kit(ready, backend=FakeBackend(), checker=FakeThumbChecker())
    before = {f: (kit(ready) / f).read_bytes() for f in files(ready)}
    checker = FakeThumbChecker()
    r = build_kit(ready, backend=FakeBackend(), checker=checker)
    assert checker.calls == [] and r.checked == 0
    assert {f: (kit(ready) / f).read_bytes() for f in files(ready)} == before


def test_an_edited_hook_is_rechecked_alone(ready):
    build_kit(ready, backend=FakeBackend(), checker=FakeThumbChecker())
    plan = load_publish(ready)
    plan.thumbnails[0].hook = "A brand new hook"
    save_publish(ready, plan)
    checker = FakeThumbChecker()
    build_kit(ready, backend=FakeBackend(), checker=checker)
    assert checker.calls == [["thumbnail-1", "cover-1"]]


def test_weak_once_is_reframed_and_passes(ready):
    backend = FakeBackend()
    r = build_kit(ready, backend=backend, checker=FakeThumbChecker(weak_once={"thumbnail-1"}))
    assert r.reframed == 1 and r.flagged == []
    t = load_publish(ready).thumbnails[0]
    assert t.frame == "f001" and t.status == "ok"
    assert any(job.stem == "f001" for job in backend.calls)
    assert t.checked == hashlib.sha256((kit(ready) / "thumbnail-1.jpg").read_bytes()).hexdigest()


def test_weak_twice_needs_you_with_the_reason(ready):
    r = build_kit(ready, backend=FakeBackend(), checker=FakeThumbChecker(weak={"cover-1"}))
    t = load_publish(ready).thumbnails[0]
    assert (t.cover_status, t.cover_reason) == ("needs_you", "cover-1 is soft")
    assert r.flagged == ["cover 1 — cover-1 is soft"]
    assert "- needs you: cover 1 — cover-1 is soft" in (kit(ready) / "kit.md").read_text()


def test_comfy_down_still_builds_and_flags(ready):
    class Down(FakeBackend):
        def generate_image(self, job):
            raise BackendError(f"{UNREACHABLE} (test)")
    r = build_kit(ready, backend=Down(), checker=FakeThumbChecker(weak={"thumbnail-2"}))
    assert (kit(ready) / "description.txt").is_file() and (kit(ready) / "thumbnail-2.jpg").is_file()
    t = load_publish(ready).thumbnails[1]
    assert (t.status, t.reason) == ("needs_you", f"thumbnail-2 is soft — {COMFY_DOWN}")
    assert any("enlarged without upscaling" in n for n in r.notes)          # covers need upscaling here


def test_a_redo_with_comfy_down_says_so(ready):
    class Down(FakeBackend):
        def generate_image(self, job):
            raise BackendError(f"{UNREACHABLE} (test)")
    build_kit(ready, backend=Down(), checker=FakeThumbChecker(), redo=(1, "thumbnail"))
    t = load_publish(ready).thumbnails[0]
    assert (t.status, t.reason) == ("needs_you", COMFY_DOWN)


def test_a_failed_upscale_falls_back_to_pillow_with_a_note(ready):
    class UpscaleBroken(FakeBackend):
        def generate_image(self, job):
            if job.template == gpu.UPSCALE_TEMPLATE:
                raise BackendError("the upscaler ran out of memory")
            return super().generate_image(job)
    r = build_kit(ready, backend=UpscaleBroken(), checker=FakeThumbChecker())
    assert (kit(ready) / "cover-1.jpg").is_file() and r.flagged == []
    note = "upscaling failed (the upscaler ran out of memory) — pictures were enlarged without it"
    assert r.notes.count(note) == 1 and note in (kit(ready) / "kit.md").read_text()


def test_redo_and_accept(ready):
    # the `voiced` story has two pictures, so two thumbnails (ruling R2)
    build_kit(ready, backend=FakeBackend(), checker=FakeThumbChecker(weak={"thumbnail-2"}))
    assert load_publish(ready).thumbnails[1].status == "needs_you"
    r = build_kit(ready, backend=FakeBackend(), checker=FakeThumbChecker(), accept=(2, "thumbnail"))
    assert load_publish(ready).thumbnails[1].status == "ok" and r.flagged == []
    before = load_publish(ready).thumbnails[0].frame
    build_kit(ready, backend=FakeBackend(), checker=FakeThumbChecker(), redo=(1, "thumbnail"))
    assert load_publish(ready).thumbnails[0].frame not in (None, before)
    with pytest.raises(StoryError, match="thumbnail 7"):
        build_kit(ready, backend=FakeBackend(), checker=FakeThumbChecker(), redo=(7, "thumbnail"))


class _WeakReframe(FakeThumbChecker):
    """Passes the first look; judges everything weak after that (the re-framed images)."""

    def check(self, story, items):
        out = super().check(story, items)
        if len(self.calls) > 1:
            return {label: ThumbVerdict("weak", "the re-frame is worse") for label in out}
        return out


def test_redo_keeps_the_better_original_and_its_frame(ready):
    build_kit(ready, backend=FakeBackend(), checker=FakeThumbChecker(weak_once={"cover-1"}))
    t = load_publish(ready).thumbnails[0]
    assert t.cover_frame == "f001" and t.cover_status == "ok"
    image = (kit(ready) / "cover-1.jpg").read_bytes()
    r = build_kit(ready, backend=FakeBackend(), checker=_WeakReframe(), redo=(1, "cover"))
    assert r.reframed == 1 and r.flagged == []
    t = load_publish(ready).thumbnails[0]
    assert (t.cover_frame, t.cover_status, t.cover_reason) == ("f001", "ok", "")
    assert (kit(ready) / "cover-1.jpg").read_bytes() == image
    assert t.cover_checked == hashlib.sha256(image).hexdigest()
    assert "cover 1: the re-frame looked worse — kept the original" in r.notes


def test_redo_without_a_checker_still_reframes(ready):
    build_kit(ready, backend=FakeBackend(), checker=None)
    r = build_kit(ready, backend=FakeBackend(), checker=None, redo=(2, "thumbnail"))
    t = load_publish(ready).thumbnails[1]
    assert r.reframed == 1 and r.checked == 0
    assert t.frame is not None and (t.status, t.reason) == ("ok", "")


def test_missing_beat_names_the_thumbnail_and_writes_nothing(ready):
    plan = load_publish(ready)
    plan.thumbnails[0].beat = "b999"
    save_publish(ready, plan)
    with pytest.raises(StoryError) as e:
        build_kit(ready, backend=FakeBackend(), checker=FakeThumbChecker())
    assert "thumbnail 1: beat b999 no longer exists" in str(e.value)
    assert not kit(ready).exists() and not (ready.export_dir / ".publish.tmp").exists()


def test_two_failing_thumbnails_are_named_together(ready):
    plan = load_publish(ready)
    plan.thumbnails[0].beat, plan.thumbnails[1].beat = "b998", "b999"
    save_publish(ready, plan)
    with pytest.raises(StoryError) as e:
        build_kit(ready, backend=FakeBackend(), checker=FakeThumbChecker())
    assert "thumbnail 1: beat b998 no longer exists" in str(e.value)
    assert "thumbnail 2: beat b999 no longer exists" in str(e.value)
    assert not kit(ready).exists() and not (ready.export_dir / ".publish.tmp").exists()


def _picture(p, n):
    """The chosen picture of thumbnail n's beat."""
    beat = load_publish(p).thumbnails[n - 1].beat
    return next(pb.image for pb in build_timeline(p).beats if pb.beat.id == beat)


def test_unreadable_pictures_are_named_and_nothing_is_written(ready):
    for n in (1, 2):
        _picture(ready, n).write_bytes(b"not a picture at all")
    before = publish_path(ready).read_bytes()
    with pytest.raises(StoryError) as e:
        build_kit(ready, backend=FakeBackend(), checker=FakeThumbChecker())
    msg = str(e.value)
    for label in ("thumbnail 1", "cover 1", "thumbnail 2", "cover 2"):
        assert f"{label}: can't read " in msg
    assert _picture(ready, 1).name in msg
    assert not kit(ready).exists() and publish_path(ready).read_bytes() == before


def test_an_unreadable_frame_is_named(ready):
    build_kit(ready, backend=FakeBackend(), checker=FakeThumbChecker(weak_once={"thumbnail-1"}))
    frame = load_publish(ready).thumbnails[0].frame
    gpu.frame_path(ready, frame).write_bytes(b"\x89PNG\r\n\x1a\n broken")
    with pytest.raises(StoryError, match=rf"thumbnail 1: can't read {frame}.png"):
        build_kit(ready, backend=FakeBackend(), checker=FakeThumbChecker())


def test_an_image_over_2mb_is_a_story_error(ready, monkeypatch):
    def too_big(img):
        raise TooBig("the image is over 2 MB even at JPEG quality 60")
    monkeypatch.setattr(build_mod, "jpeg_bytes", too_big)
    with pytest.raises(StoryError, match="thumbnail 1: the image is over 2 MB"):
        build_kit(ready, backend=FakeBackend(), checker=None)
    assert not kit(ready).exists()


def test_a_repicked_picture_drops_the_old_reframe(ready):
    build_kit(ready, backend=FakeBackend(), checker=FakeThumbChecker(weak_once={"thumbnail-1"}))
    t = load_publish(ready).thumbnails[0]
    assert t.frame == "f001"
    picture = _picture(ready, 1)
    with Image.open(picture) as img:
        size = img.size
    png(picture, size, color=(10, 200, 30))                  # the beat now shows another picture
    checker = FakeThumbChecker()
    r = build_kit(ready, backend=FakeBackend(), checker=checker)
    t = load_publish(ready).thumbnails[0]
    assert (t.frame, t.status) == (None, "ok")
    assert "thumbnail 1: the picture changed — re-framed copy dropped" in r.notes
    assert "thumbnail-1" in checker.calls[0]                 # drawn from the new picture and checked again


def test_over_limit_field_is_named(ready):
    plan = load_publish(ready)
    plan.title = "x" * 101
    save_publish(ready, plan)
    with pytest.raises(StoryError, match="title: 101 characters"):
        build_kit(ready, backend=FakeBackend(), checker=FakeThumbChecker())


def test_script_change_note(ready):
    plan = load_publish(ready)
    plan.drafted_from = "older"
    save_publish(ready, plan)
    r = build_kit(ready, backend=FakeBackend(), checker=None)
    assert any("script changed" in n for n in r.notes)
    assert "script changed" in (kit(ready) / "kit.md").read_text()
