import json
import os
import subprocess
from pathlib import Path

import pytest
import yaml
from typer.testing import CliRunner

from filmkit.audio.voices import AuditionRecord
from filmkit.backends.fake import FakeBackend
from filmkit.audio.backend import FakeVoiceBackend
from storykit.auto import Brains, DecisionLog, TARGET_RATE, rank_auditions, run_auto
from storykit.brain.boarder import FakeBoarder
from storykit.brain.image_check import FakeImageChecker, ImageVerdict
from storykit.brain.sheet_pick import FakeSheetPicker
from storykit.brain.writer import FakeWriter
from filmkit.brain.voices import FakeVoiceDrafter
from storykit.cli import app
from storykit.brain.music_plan import FakeMusicPlanner
from storykit.brain.sound_plan import FakeSoundPlanner
from storykit.brain.publish import FakePublisher
from storykit.brain.thumbs import FakeThumbChecker
from filmkit.audio.sfx import FakeSoundBackend
from storykit.sound.plan import load_picks as load_sound_picks, load_plan as load_sound_plan
from storykit.music.backend import FakeMusicBackend
from storykit.music.plan import load_picks, load_plan
from storykit.music.takes import cue_dir
from storykit.models import ImageProblem, ImageTake, SheetTake
from storykit.project import StoryProject

runner = CliRunner()


def aud(i, verdict="pass", wer=0.0, text="one two three four five six", duration=2.0):
    return AuditionRecord(audition_id=f"a{i:03d}", text=text, instruct="", seed=1, engine="e", file="x.wav",
                          duration=duration, created="x", verdict=verdict, wer=wer)


def test_rank_empty():
    assert rank_auditions([]) is None


def test_rank_pass_beats_fail_and_wer():
    best, why = rank_auditions([aud(1, "fail", 0.0), aud(2, "pass", 0.2), aud(3, "pass", 0.1)])
    assert best.audition_id == "a003" and why.startswith("passed, WER 0.10")


def test_rank_wer_unknown_last_then_rate_then_id():
    assert rank_auditions([aud(1, wer=None), aud(2, wer=0.3)])[0].audition_id == "a002"
    # 6 words: 2.0s -> 3.0 w/s, 2.3s -> 2.6 w/s (the target)
    assert TARGET_RATE == 2.6
    assert rank_auditions([aud(1, duration=2.0), aud(2, duration=2.3)])[0].audition_id == "a002"
    assert rank_auditions([aud(1, duration=None), aud(2, duration=9.0)])[0].audition_id == "a002"
    assert rank_auditions([aud(2), aud(1)])[0].audition_id == "a001"


def test_rank_why_text():
    _, why = rank_auditions([aud(1, "pass", 0.0, duration=2.0)])
    assert why == "passed, WER 0.00, 3.0 words/s"
    _, why = rank_auditions([aud(1, "fail", None, duration=None)])
    assert why == "did not pass"


def test_rank_prefers_a_word_for_word_audition():
    # a recording that dropped a word fails its check, so a word-for-word one ranks first even at a higher WER
    dropped = aud(1, "fail", 0.0)
    dropped.reasons.append('words differ from the text: dropped "really"')
    best, _ = rank_auditions([dropped, aud(2, "pass", 0.1)])
    assert best.audition_id == "a002"


def test_rank_puts_an_unchecked_audition_before_a_failed_one():
    # approve accepts an unchecked audition without force, never a failed one
    best, why = rank_auditions([aud(1, "fail", 0.0), aud(2, None, None), aud(3, "pass", 0.3)])
    assert best.audition_id == "a003"
    best, why = rank_auditions([aud(1, "fail", 0.0), aud(2, None, None)])
    assert best.audition_id == "a002" and why.startswith("unchecked")


NEUTRAL = "This is how I sound when I tell the story."


class _Heard(FakeVoiceBackend):
    """Transcribes each audition as the next of `heard` (the last one repeats)."""

    def __init__(self, heard):
        super().__init__()
        self.heard = list(heard)

    def transcribe(self, wav, language=None):
        self.calls.append(("transcribe", {"wav": wav, "language": language}))
        return self.heard.pop(0) if len(self.heard) > 1 else self.heard[0]


def _narrator(make_story):
    from filmkit.audio.voices import VoiceSpec, save_voice_at
    from storykit.models import CastEntry
    p = make_story()
    p.write_cast_if_absent("narrator", CastEntry(kind="voice", name="Narrator"))
    save_voice_at(p.voice_dir("narrator"), VoiceSpec(description="calm", instruct="calm"))
    return p


def test_auto_never_approves_an_audition_that_drops_words(make_story):
    from filmkit.audio.voices import list_auditions_at, load_voice_at
    from storykit.auto import _do_voices
    p = _narrator(make_story)
    log, needs = DecisionLog(), []
    _do_voices(p, _Heard(["This is how I sound when I tell the."]), FakeVoiceDrafter(), ["narrator"], log, needs)
    assert load_voice_at(p.voice_dir("narrator")).approved is None
    assert len(list_auditions_at(p.voice_dir("narrator"))) == 2 * p.story.voice.candidates   # one more round
    assert needs == ["narrator voice"]
    flagged = [d for d in log.decisions if d.flag]
    assert len(flagged) == 1 and 'dropped "story"' in flagged[0].why


def test_auto_approves_a_word_for_word_audition_from_the_extra_round(make_story):
    from filmkit.audio.voices import load_voice_at
    from storykit.auto import _do_voices
    p = _narrator(make_story)
    n = p.story.voice.candidates
    log, needs = DecisionLog(), []
    _do_voices(p, _Heard(["Really. " + NEUTRAL] * n + [NEUTRAL]), FakeVoiceDrafter(), ["narrator"], log, needs)
    spec = load_voice_at(p.voice_dir("narrator"))
    assert int(spec.approved[1:]) > n and spec.ref_text == NEUTRAL      # one of the extra round
    assert needs == [] and not any(d.flag for d in log.decisions)


def test_decision_log_appends_sections(make_story):
    p = make_story()
    log = DecisionLog()
    path = log.write(p, started="2026-01-01T00:00:00+00:00", seconds=3.2, usage={})
    assert "no decisions needed" in path.read_text()
    log.add("sheet", "tom", "picked s002", "clean | views", flag=True)
    log.write(p, started="2026-01-02T00:00:00+00:00", seconds=1.0, usage={"calls": 2, "cost_usd": 0.5})
    text = path.read_text()
    assert text.count("## Run ") == 2 and "| sheet | tom | **needs you:** picked s002 | clean \\| views |" in text
    assert "Brain: 2 calls, $0.50" in text


# --- orchestration ---------------------------------------------------------------------------------

SCRIPT = """# Tiny

Old Tom watched the tide roll in over the harbour wall.

OLD TOM: The sea is restless tonight.

The gulls circled above the quiet town.

Then the storm arrived and the boats rushed home.
"""


@pytest.fixture(autouse=True)
def fakes(monkeypatch):
    for v in ("FILMKIT_FAKE", "FILMKIT_FAKE_VOICE", "FILMKIT_FAKE_BRAIN"):
        monkeypatch.setenv(v, "1")
    monkeypatch.delenv("FILMKIT_FAKE_BRAIN_FAIL", raising=False)


def fast(p):
    cfg = yaml.safe_load(p.root.joinpath("story.yaml").read_text())
    cfg["timing"] = {"title_s": 0.5, "chapter_s": 0.5, "min_beat_s": 0.5, "crossfade_s": 0.1,
                     "overlay_s": 0.5, "lead_s": 0.1, "gap_s": 0.1, "tail_s": 0.1}
    cfg["music"] = {**cfg.get("music", {}), "min_gen_s": 4, "margin_s": 9, "candidates": 1}
    p.root.joinpath("story.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False))
    return StoryProject.load(p.root)


def brains(**kw):
    base = dict(writer=FakeWriter(), boarder=FakeBoarder(), picker=FakeSheetPicker(), drafter=FakeVoiceDrafter(),
                checker=FakeImageChecker(), music_planner=FakeMusicPlanner(), sound_planner=FakeSoundPlanner(),
                publisher=FakePublisher(), thumb_checker=FakeThumbChecker())
    base.update(kw)
    return Brains(**base)


@pytest.fixture
def proj(make_story):
    return fast(make_story(script=SCRIPT, aspect="9:16"))


def go(p, **kw):
    b = kw.pop("brains", None) or brains()
    kw.setdefault("music_backend", FakeMusicBackend())
    kw.setdefault("sound_backend", FakeSoundBackend())
    return run_auto(p, brains=b, image_backend=FakeBackend(), voice_backend=FakeVoiceBackend(), **kw)


class Everything(set):
    def __contains__(self, item):
        return True


def test_rewrite_path(proj):
    log = DecisionLog()
    picker = FakeSheetPicker()
    picker.none_first = Everything()
    go(proj, brains=brains(picker=picker), preview=True, log=log)
    n = proj.story.images.sheet_candidates
    cids = [c for c, e in proj.cast().items() if e.kind != "voice"]
    assert cids
    for cid in cids:
        assert proj.cast()[cid].description.endswith("(literal)")
        assert len(proj.records(proj.cast_dir(cid) / "sheets", SheetTake)) == 2 * n
        assert proj.cast()[cid].sheet == f"s{n + 1:03d}"
        what = [d.what for d in log.decisions if d.item == cid and d.stage == "sheet"]
        assert what == ["rewrote the description", f"picked s{n + 1:03d}"]


class CropChecker:
    name = "crop"

    """Fails every take of the first image beat it sees."""

    def __init__(self, move_fix=""):
        self.beat_id, self.move_fix = None, move_fix

    def check(self, story, beat, image, sheets, prompt_used):
        self.beat_id = self.beat_id or beat.id
        if beat.id == self.beat_id:
            return ImageVerdict("fail", [ImageProblem(severity="blocker", what="subject cropped")], "", "r",
                                move_fix=self.move_fix)
        return ImageVerdict("pass")


def first_image_beat(p):
    return next(b for b in p.storyboard().beats if b.kind == "image")


def test_move_fix_applied(proj):
    log = DecisionLog()
    checker = CropChecker("still")
    res = go(proj, brains=brains(checker=checker), preview=True, log=log)
    bid = checker.beat_id
    assert first_image_beat(proj).id == bid and first_image_beat(proj).move == "still"
    d = next(d for d in log.decisions if d.stage == "image")
    assert d.item == bid and d.what.endswith("→ still") and not d.flag
    assert f"{bid} image" not in res.needs_you
    from storykit.report import story_status, _NoClient
    assert bid not in story_status(proj, client=_NoClient()).images_needs_you
    assert bid not in (proj.export_dir / "report.md").read_text().split("## Needs you")[1].split("##")[0]


def test_blocker_without_move_fix_is_flagged(proj):
    log = DecisionLog()
    checker = CropChecker()
    res = go(proj, brains=brains(checker=checker), preview=True, log=log)
    bid = checker.beat_id
    d = next(d for d in log.decisions if d.stage == "image")
    assert d.what == "kept best take (1 blockers)" and d.why == "subject cropped" and d.flag
    assert f"{bid} image" in res.needs_you
    assert "needs you" in res.decisions.read_text()


def test_failing_image_backend_stops_before_any_generation(proj, monkeypatch):
    import storykit.auto as auto
    called = []
    monkeypatch.setattr(auto, "make_sheets", lambda *a, **k: called.append(1))

    class Down(FakeBackend):
        def check(self, templates):
            from filmkit.backends import Problem as BP
            return [BP("ComfyUI is not reachable")]

    from storykit.project import StoryError
    with pytest.raises(StoryError, match="not reachable"):
        run_auto(proj, brains=brains(), image_backend=Down(), voice_backend=FakeVoiceBackend(),
                 music_backend=FakeMusicBackend(), sound_backend=FakeSoundBackend())
    assert not called and proj.storyboard() is None


class _DropsLastWord(FakeVoiceBackend):
    """Every recording drops its line's last word (like the acceptance run's a004 dropping "Really.")."""

    def transcribe(self, wav, language=None):
        return " ".join(super().transcribe(wav, language).split()[:-1])


def test_auto_stops_with_the_reason_when_no_audition_can_be_approved(proj):
    from storykit.project import StoryError
    with pytest.raises(StoryError) as exc:
        run_auto(proj, brains=brains(), image_backend=FakeBackend(), voice_backend=_DropsLastWord(),
                 music_backend=FakeMusicBackend(), sound_backend=FakeSoundBackend())
    message = str(exc.value)
    assert "no audition passed its check" in message and "dropped" in message
    assert "export/decisions.md" in message
    assert "Approve anyway" in message and "acs story approve voice" in message and "--force" in message
    assert "needs you" in (proj.export_dir / "decisions.md").read_text()
    assert not any(t for t in proj.root.joinpath("beats").rglob("t*.wav"))     # no line was spoken


# --- music -----------------------------------------------------------------------------------------

@pytest.fixture
def mproj(make_story):
    from .conftest import TWO_CHAPTERS
    return fast(make_story(script=TWO_CHAPTERS))


def takes_made(p):
    return sorted(f.name for f in (p.root / "music").rglob("m*.yaml"))


def test_auto_picks_one_music_take_per_cue_and_logs_it(mproj):
    log = DecisionLog()
    go(mproj, preview=True, log=log)
    plan = load_plan(mproj)
    assert len(plan.cues) == 2
    assert set(load_picks(mproj)) == {c.id for c in plan.cues}
    rows = [d for d in log.decisions if d.stage == "music"]
    assert any(d.what == "drafted the music plan" for d in rows)
    for c in plan.cues:
        d = next(d for d in rows if d.item == c.id and d.what.startswith("picked m"))
        assert d.why and not d.flag
    assert "| music |" in (mproj.export_dir / "decisions.md").read_text()


def test_second_auto_makes_no_new_music(mproj):
    go(mproj, preview=True)
    before, picks = takes_made(mproj), load_picks(mproj)
    backend = FakeMusicBackend()
    log = DecisionLog()
    go(mproj, preview=True, music_backend=backend, log=log)
    assert backend.jobs == [] and takes_made(mproj) == before and load_picks(mproj) == picks
    assert not [d for d in log.decisions if d.stage == "music"]


def test_all_failing_cue_is_flagged(mproj):
    log = DecisionLog()
    res = go(mproj, preview=True, music_backend=FakeMusicBackend(fail_stems={"m001", "m002"}), log=log)
    assert load_picks(mproj) == {}
    assert "c01 music" in res.needs_you and "c02 music" in res.needs_you
    assert all(d.flag for d in log.decisions if d.stage == "music" and d.item in ("c01", "c02")
               and "picked" not in d.what and not d.what.startswith("made"))
    assert {d.item for d in log.decisions if d.stage == "music" and d.what.startswith("made")} == {"c01", "c02"}


def test_a_cue_with_no_passing_take_gets_one_more_round(mproj):
    import dataclasses

    class ShortFirst(FakeMusicBackend):
        """The first take stops far too early, as ACE-Step sometimes does."""
        def generate(self, job, template):
            if not self.jobs:
                job = dataclasses.replace(job, seconds=job.seconds / 3)
            return super().generate(job, template)

    log = DecisionLog()
    res = go(mproj, preview=True, music_backend=ShortFirst(), log=log)
    plan = load_plan(mproj)
    assert set(load_picks(mproj)) == {c.id for c in plan.cues}
    assert not [n for n in res.needs_you if n.endswith("music")]
    [more] = [d for d in log.decisions if d.stage == "music" and d.what.startswith("made")]
    assert more.item == "c01" and more.what == "made 1 more"


def test_a_failed_music_pick_is_listed_again_on_a_later_run(mproj):
    go(mproj, preview=True)
    f = cue_dir(mproj, "c02") / f"{load_picks(mproj)['c02']}.yaml"
    d = yaml.safe_load(f.read_text())
    d["verdict"], d["reasons"] = "fail", ["5 words heard"]
    f.write_text(yaml.safe_dump(d))
    log = DecisionLog()
    res = go(mproj, preview=True, log=log)
    assert "c02 music" in res.needs_you and "c01 music" not in res.needs_you
    [row] = [x for x in log.decisions if x.stage == "music"]
    assert (row.item, row.flag, row.why) == ("c02", True, "5 words heard") and row.what.startswith("kept m")


def test_own_file_is_used_without_generation(mproj):
    import shutil
    # draft the plan first so the cue ids are known, then drop in an own file
    go(mproj, preview=True)
    backend = FakeMusicBackend()
    d = cue_dir(mproj, "c01")
    for f in d.iterdir():
        if f.is_file():
            f.unlink()
    shutil.copy(next(cue_dir(mproj, "c02").glob("m*.bed.wav")), d / "own.wav")
    log = DecisionLog()
    go(mproj, preview=True, music_backend=backend, log=log)
    assert backend.jobs == []
    own = [x for x in log.decisions if x.stage == "music" and x.item == "c01"]
    assert len(own) == 1 and own[0].what in ("using your file own.wav", "looped your file own.wav")


def test_music_disabled_has_no_stage_and_no_check(make_story):
    p = fast(make_story(script=SCRIPT, aspect="9:16", music={"enabled": False}))
    log = DecisionLog()

    class Boom(FakeMusicBackend):
        def check(self, template):
            raise AssertionError("checked")

    go(p, preview=True, log=log, music_backend=Boom())
    assert not [d for d in log.decisions if d.stage == "music"]
    assert not (p.root / "music").exists()
    run_auto(p, brains=brains(), image_backend=FakeBackend(), voice_backend=FakeVoiceBackend(), preview=True,
             sound_backend=FakeSoundBackend())


def test_music_enabled_without_backend_is_an_error(proj):
    from storykit.project import StoryError
    with pytest.raises(StoryError, match="no music backend"):
        run_auto(proj, brains=brains(), image_backend=FakeBackend(), voice_backend=FakeVoiceBackend())


def test_down_music_backend_stops_before_generation(proj):
    from storykit.project import StoryError

    class Down(FakeMusicBackend):
        def check(self, template):
            return ["ComfyUI music is not reachable"]

    with pytest.raises(StoryError, match="music is not reachable"):
        go(proj, music_backend=Down())
    assert proj.storyboard() is None


# --- sound -----------------------------------------------------------------------------------------

def test_auto_drafts_and_picks_sound_and_logs_it(mproj):
    log = DecisionLog()
    res = go(mproj, preview=True, log=log)
    plan = load_sound_plan(mproj)
    assert plan is not None and {c.id for c in plan.cues()} == {"a01", "e01"}
    assert set(load_sound_picks(mproj)) == {"a01", "e01"}
    rows = [d for d in log.decisions if d.stage == "sound"]
    assert any(d.what.startswith("drafted the sound plan") for d in rows)
    for cid in ("a01", "e01"):
        d = next(d for d in rows if d.item == cid and d.what.startswith("picked x"))
        assert d.why and not d.flag
    assert "| sound |" in (mproj.export_dir / "decisions.md").read_text()
    assert not [n for n in res.needs_you if n.endswith("sound")]
    assert "sound" in (mproj.export_dir / "report.md").read_text().lower()


def test_auto_sound_failing_cue_gets_one_more_round_and_is_flagged(mproj):
    log = DecisionLog()
    res = go(mproj, preview=True, log=log, sound_backend=FakeSoundBackend(fail_stems={"x001", "x002", "x003", "x004"}))
    assert "a01 sound" in res.needs_you and "e01 sound" in res.needs_you
    assert {d.item for d in log.decisions if d.stage == "sound" and d.what.startswith("made")} == {"a01", "e01"}
    gave_up = [d for d in log.decisions if d.stage == "sound" and d.what == "no sound could be made"]
    assert gave_up and all(d.flag and "last: fake sound failure" in d.why for d in gave_up)


def test_auto_stops_with_the_licence_url_when_the_backend_is_down(mproj):
    from filmkit.audio.sfx import SoundBackendDown
    from storykit.project import StoryError

    class Gated(FakeSoundBackend):
        def generate(self, job):
            self.jobs.append(job)
            raise SoundBackendDown("Stable Audio 3 needs its licence accepted: open https://huggingface.co/x")

    backend = Gated()
    with pytest.raises(StoryError, match="https://huggingface.co/x"):
        go(mproj, preview=True, sound_backend=backend)
    assert len(backend.jobs) == 1


def test_second_auto_makes_no_new_sound(mproj):
    go(mproj, preview=True)
    picks = load_sound_picks(mproj)
    backend = FakeSoundBackend()
    log = DecisionLog()
    go(mproj, preview=True, sound_backend=backend, log=log)
    assert backend.jobs == [] and load_sound_picks(mproj) == picks
    assert not [d for d in log.decisions if d.stage == "sound"]


def test_sound_disabled_has_no_stage_and_no_check(make_story):
    p = fast(make_story(script=SCRIPT, aspect="9:16", sound={"enabled": False}))
    log = DecisionLog()

    class Boom(FakeSoundBackend):
        def check(self):
            raise AssertionError("checked")

    go(p, preview=True, log=log, sound_backend=Boom())
    assert not [d for d in log.decisions if d.stage == "sound"]
    assert not (p.root / "sound").exists()


def test_sound_enabled_without_backend_is_an_error(proj):
    from storykit.project import StoryError
    with pytest.raises(StoryError, match="no sound backend"):
        run_auto(proj, brains=brains(), image_backend=FakeBackend(), voice_backend=FakeVoiceBackend(),
                 music_backend=FakeMusicBackend())


def test_down_sound_backend_stops_before_generation(proj):
    from storykit.project import StoryError

    class Down(FakeSoundBackend):
        def check(self):
            return ["no Stable Audio runtime at /nowhere"]

    with pytest.raises(StoryError, match="no Stable Audio runtime"):
        go(proj, sound_backend=Down())
    assert proj.storyboard() is None


def test_auto_reboards_a_changed_script_and_keeps_the_rest(mproj):
    go(mproj, preview=True)
    pictures = {f.stat().st_ino for f in (mproj.root / "beats").rglob("i*.png")}
    script = mproj.script_path
    script.write_text(script.read_text().replace("The siege ended.", "The siege ended. A new empire began."))
    log = DecisionLog()
    go(StoryProject.load(mproj.root), preview=True, log=log)
    row = next(d for d in log.decisions if d.stage == "board")
    assert row.what.startswith("reused 2 of 3 chapters") and row.why == "the script changed"
    board = StoryProject.load(mproj.root).storyboard()
    assert board.script_hash != "" and all(b.image for b in board.beats if b.kind == "image")
    fortress = next(b for b in board.beats if b.lines and "fortress" in b.lines[0].text)
    kept = mproj.root / "beats" / fortress.id / "images" / f"{fortress.image}.png"
    assert kept.stat().st_ino in pictures                    # chapter One's picture was carried, not redrawn


# --- publish ---------------------------------------------------------------------------------------

def test_auto_makes_the_publish_kit(mproj):
    log = DecisionLog()
    go(mproj, preview=True, log=log)
    row = next(d for d in log.decisions if d.stage == "publish")
    assert row.what.startswith("made the kit (") and (mproj.export_dir / "publish" / "kit.md").is_file()


def test_auto_lists_a_weak_thumbnail_for_you(mproj):
    log = DecisionLog()
    res = go(mproj, brains=brains(thumb_checker=FakeThumbChecker(weak={"cover-1"})), preview=True, log=log)
    row = next(d for d in log.decisions if d.stage == "publish" and d.flag)
    assert (row.item, row.what, row.why) == ("cover 1", "kept for you to check", "cover-1 is soft")
    assert "cover 1" in res.needs_you and "cover 1 thumbnail" not in res.needs_you
    made = next(d for d in log.decisions if d.stage == "publish" and not d.flag)
    assert made.what.endswith(", 1 re-framed)")


class _BrokenPublisher:
    def draft(self, brief, problems):
        from filmkit.brain import BrainError
        raise BrainError("timeout", "claude timed out")


def test_a_failed_publish_kit_is_flagged_and_the_run_still_renders(mproj):
    log = DecisionLog()
    res = go(mproj, brains=brains(publisher=_BrokenPublisher()), preview=True, log=log)
    assert res.video.is_file()
    row = next(d for d in log.decisions if d.stage == "publish")
    assert (row.item, row.what, row.flag) == ("export/publish", "no kit made", True) and "timed out" in row.why
    assert "publish kit" in res.needs_you and not (mproj.export_dir / "publish").exists()
    assert "**needs you:** no kit made" in res.decisions.read_text()


def test_a_broken_publish_yaml_is_flagged_and_the_run_still_renders(mproj):
    (mproj.root / "publish.yaml").write_text("title: [unclosed\n", encoding="utf-8")
    log = DecisionLog()
    res = go(mproj, preview=True, log=log)
    assert res.video.is_file() and "publish kit" in res.needs_you
    assert next(d for d in log.decisions if d.stage == "publish").what == "no kit made"


def test_auto_closes_the_voice_runtime_before_drawing_the_pictures(proj):
    events = []

    class Voice(FakeVoiceBackend):
        def synthesize(self, text, **kw):
            events.append("voice")
            return super().synthesize(text, **kw)

        def transcribe(self, wav, language=None):
            events.append("voice")
            return super().transcribe(wav, language)

        def close(self):
            events.append("close")

    class Images(FakeBackend):
        def generate_image(self, job):
            events.append("image")
            return super().generate_image(job)

    run_auto(proj, brains=brains(), image_backend=Images(), voice_backend=Voice(), preview=True,
             music_backend=FakeMusicBackend(), sound_backend=FakeSoundBackend())
    last_voice = max(i for i, e in enumerate(events) if e == "voice")
    after = events[last_voice + 1:]
    assert "image" in after and "close" in after[:after.index("image")]   # the models are let go first
