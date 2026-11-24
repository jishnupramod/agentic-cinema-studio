from __future__ import annotations

import pytest
import yaml
from PIL import Image
from typer.testing import CliRunner

from filmkit.comfy.client import ComfyError
from storykit.cli import app
from storykit.models import ImageProblem, ImageTake, LineTake
from storykit.project import StoryProject
from storykit.report import story_status, write_contact_sheet, write_report

from .conftest import set_story_fields
from .test_cli_images import SCRIPT, boarded, fakes  # noqa: F401

runner = CliRunner()


def run(*args):
    r = runner.invoke(app, list(args))
    assert r.exit_code == 0, r.output
    return r


class Stub:
    def __init__(self, gb=None, exc=None):
        self.gb, self.exc = gb, exc

    def memory_used_gb(self):
        if self.exc:
            raise self.exc
        return self.gb


def load(d):
    return StoryProject.load(d)


def test_fresh_story_next_write(tmp_path):
    d = tmp_path / "s"
    run("new", str(d), "--topic", "the fall of a fortress")
    st = story_status(load(d))
    assert st.next_command == "acs story write"


def test_script_no_board_next_board(tmp_path):
    d = tmp_path / "s"
    src = tmp_path / "src.md"
    src.write_text(SCRIPT, encoding="utf-8")
    run("new", str(d), "--script", str(src))
    assert story_status(load(d)).next_command == "acs story board"


def test_progression(boarded):  # noqa: F811
    d = boarded
    p = load(d)
    st = story_status(p)
    assert st.next_command == "acs story cast" and st.cast_missing and not st.script_changed
    run("cast", "--count", "1", "-p", str(d))
    for cid, e in p.cast().items():
        if e.kind != "voice":
            run("approve", "sheet", cid, "s001", "-p", str(d))
        if e.kind != "place":
            run("approve", "voice", cid, "a001", "-p", str(d))
    st = story_status(load(d))
    assert st.cast_missing == [] and st.next_command == "acs story voice"
    assert st.lines_total > 0 and st.lines_picked == 0
    run("voice", "-p", str(d))
    st = story_status(load(d))
    assert st.lines_picked == st.lines_total and st.lines_stale == [] and st.next_command == "acs story music"
    cfg = yaml.safe_load((d / "story.yaml").read_text(encoding="utf-8"))
    cfg["music"] = {"min_gen_s": 4, "margin_s": 9, "candidates": 1}
    cfg["sound"] = {"enabled": False}  # this test is about the other stages
    (d / "story.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")
    run("music", "-p", str(d))
    run("approve", "music", "c01", "m001", "-p", str(d))
    st = story_status(load(d))
    assert st.music_picked == st.music_total == 1 and st.next_command == "acs story images"
    run("images", "-p", str(d))
    st = story_status(load(d))
    assert st.images_total > 0 and st.images_picked == st.images_total
    assert st.next_command == "acs story render"
    out = run("status", "-p", str(d)).output
    assert "next: acs story render" in out


@pytest.fixture(scope="module")
def done_template(tmp_path_factory):
    """A finished story (voiced, music picked, imaged), built once per module and copied per test."""
    mp = pytest.MonkeyPatch()
    for v in ("FILMKIT_FAKE", "FILMKIT_FAKE_VOICE", "FILMKIT_FAKE_BRAIN"):
        mp.setenv(v, "1")
    mp.delenv("FILMKIT_FAKE_BRAIN_FAIL", raising=False)
    try:
        base = tmp_path_factory.mktemp("done")
        d, src = base / "s", base / "src.md"
        src.write_text(SCRIPT, encoding="utf-8")
        run("new", str(d), "--script", str(src), "--title", "The Fall")
        run("board", "-p", str(d))
        run("cast", "--count", "1", "-p", str(d))
        for cid, e in load(d).cast().items():
            if e.kind != "voice":
                run("approve", "sheet", cid, "s001", "-p", str(d))
            if e.kind != "place":
                run("approve", "voice", cid, "a001", "-p", str(d))
        run("voice", "-p", str(d))
        seed_music(d)
        run("images", "-p", str(d))
        return d
    finally:
        mp.undo()


def seed_music(d):
    """Plan + one generated candidate + pick for each cue, through the library (no CLI, short margin)."""
    from filmkit.audio.backend import FakeVoiceBackend
    from storykit.brain.music_plan import FakeMusicPlanner, chapter_texts
    from storykit.music.backend import FakeMusicBackend
    from storykit.music.plan import set_pick, voiced_spans, write_plan_if_absent
    from storykit.music.takes import generate_candidate

    cfg = yaml.safe_load((d / "story.yaml").read_text(encoding="utf-8"))
    cfg["music"] = {"min_gen_s": 4, "margin_s": 9, "candidates": 1}
    cfg["sound"] = {"enabled": False}  # these tests are about the other stages
    (d / "story.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")
    p = load(d)
    spans = voiced_spans(p)
    plan = FakeMusicPlanner().plan(p.story, chapter_texts(p, spans))
    write_plan_if_absent(p, plan)
    for span, cue in zip(spans, plan.cues):
        take = generate_candidate(p, FakeMusicBackend(), FakeVoiceBackend(), cue, span)
        set_pick(p, cue.id, take.take_id)


@pytest.fixture
def done(done_template, tmp_path):
    import shutil
    d = tmp_path / "s"
    shutil.copytree(done_template, d)
    return d


def test_script_changed(done):
    (done / "script.md").write_text(SCRIPT + "\nAn extra sentence here.\n", encoding="utf-8")
    st = story_status(load(done))
    assert st.script_changed and st.next_command == "acs story board"


def test_pronunciation_edit_marks_lines_stale(done):
    f = done / "story.yaml"
    data = yaml.safe_load(f.read_text(encoding="utf-8"))
    data["pronounce"] = {"fortress": "fort-ress"}
    f.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    st = story_status(load(done))
    assert st.lines_stale and all("line" in s for s in st.lines_stale)
    assert st.lines_picked < st.lines_total and st.next_command == "acs story voice"


def test_sheet_reapproval_marks_images_stale(done):
    p = load(done)
    cid = next(c for c, e in p.cast().items() if e.kind != "voice")
    run("cast", cid, "--no-voices", "--count", "2", "-p", str(done))
    run("approve", "sheet", cid, "s002", "-p", str(done))
    st = story_status(load(done))
    assert st.images_stale and st.images_picked < st.images_total
    assert st.next_command == "acs story images"


def fail_image(p, beat_id):
    folder = p.beat_images_dir(beat_id)
    t = p.records(folder, ImageTake)[0]
    t = t.model_copy(update={"verdict": "fail", "problems": [ImageProblem(severity="blocker", what="six fingers")]})
    p.write_record(folder, t, t.take_id)


def test_needs_you_from_picked_take(done):
    p = load(done)
    bid = next(b.id for b in p.storyboard().beats if b.kind == "image")
    fail_image(p, bid)
    st = story_status(p)
    assert st.images_needs_you == [bid] and st.images_stale == []
    lbeat = next(b for b in p.storyboard().beats if b.lines)
    folder = p.line_dir(lbeat.id, 1)
    t = p.records(folder, LineTake)[0]
    p.write_record(folder, t.model_copy(update={"verdict": "fail", "reasons": ["too fast"]}), t.take_id)
    assert story_status(p).lines_needs_you == [f"{lbeat.id} line 1"]


@pytest.mark.parametrize("stub,expect", [(Stub(30.1), True), (Stub(10.0), False), (Stub(26.4), False),
                                         (Stub(exc=ComfyError("down")), False),
                                         (Stub(exc=RuntimeError("x")), False)])
def test_memory_warning(done, monkeypatch, stub, expect):
    monkeypatch.delenv("FILMKIT_FAKE", raising=False)
    st = story_status(load(done), client=stub)
    assert bool(st.warnings) == expect
    if expect:
        assert "30.1 GB" in st.warnings[0] and "restart ComfyUI before acs story images" in st.warnings[0]


def test_no_memory_warning_when_fake(done):
    assert story_status(load(done), client=Stub(40)).warnings == []


def test_contact_sheet(done):
    p = load(done)
    bid = next(b.id for b in p.storyboard().beats if b.kind == "image")
    fail_image(p, bid)
    path = write_contact_sheet(p, None)
    assert path == p.export_dir / "contact_sheet.png"
    im = Image.open(path).convert("RGB")
    n = len(p.storyboard().beats)
    cols = 4
    rows = -(-n // cols)
    assert im.width >= cols * 360 and im.height > rows * 150
    reds = sum(1 for x in range(0, im.width, 2) for y in range(0, im.height, 2)
               if (lambda c: c[0] > 200 and c[1] < 60 and c[2] < 60)(im.getpixel((x, y))))
    assert reds > 50


def test_contact_sheet_columns_916(make_story):
    from storykit.models import Beat, Storyboard
    p = make_story(aspect="9:16")
    beats = [Beat(id=f"b{i:03d}", kind="image", picture="x", hold=2.0) for i in range(1, 7)]
    p.save_storyboard(Storyboard(script_hash="h", beats=beats))
    im = Image.open(write_contact_sheet(p, None))
    assert im.width < 4 * 360 and im.width >= 3 * 360


def set_picked_engine(p, engine):
    """Re-label the engine on every picked line take, as if that engine had made them."""
    for b in p.storyboard().beats:
        for n, line in enumerate(b.lines, 1):
            folder = p.line_dir(b.id, n)
            for t in p.records(folder, LineTake):
                if t.take_id == line.take:
                    p.write_record(folder, t.model_copy(update={"engine": engine}), t.take_id)


def test_report_licence_line_follows_the_engine_of_picked_takes(done):
    p = load(done)
    assert "Voice licence" not in write_report(p, None).read_text(encoding="utf-8")   # qwen3 made them
    set_picked_engine(p, "omnivoice")
    text = write_report(p, None).read_text(encoding="utf-8")
    assert "- Voice licence: OmniVoice weights are CC-BY-NC" in text


def test_report_skips_an_engine_it_cannot_parse(done):
    p = load(done)
    set_picked_engine(p, "")
    assert "Voice licence" not in write_report(p, None).read_text(encoding="utf-8")


def test_report(done):
    p = load(done)
    set_picked_engine(p, "omnivoice")  # the licence note is for the non-commercial engine
    bid = next(b.id for b in p.storyboard().beats if b.kind == "image")
    fail_image(p, bid)
    p.log_usage("images", type("S", (), {"calls": 3, "seconds": 12.0, "cost_usd": 0.5})())
    (p.sources_path).write_text("sources", encoding="utf-8")
    path = write_report(p, None)
    text = path.read_text(encoding="utf-8")
    assert path == p.export_dir / "report.md"
    assert "OmniVoice weights are CC-BY-NC" in text
    assert "six fingers" in text and bid in text
    assert "3 calls" in text and "$0.50" in text
    assert "sources.md" in text and "needs you" in text.lower()


def test_report_no_licence_note_for_other_engine(make_story):
    from storykit.models import Beat, Storyboard
    p = make_story(voice={"engine": "kokoro"})
    p.save_storyboard(Storyboard(script_hash="h", beats=[Beat(id="b001", kind="image", picture="x", hold=2.0)]))
    text = write_report(p, None).read_text(encoding="utf-8")
    assert "CC-BY-NC" not in text and "kokoro" in text and "Voice licence" not in text


def test_status_after_failed_images_points_at_images_which_retries(done, monkeypatch):
    from filmkit.backends import BackendError
    from filmkit.backends.fake import FakeBackend
    from storykit import cli

    class Broken(FakeBackend):
        def generate_image(self, job):
            raise BackendError("comfy job failed")

    p = load(done)
    bid = next(b.id for b in p.storyboard().beats if b.kind == "image")
    p.update_beat(bid, lambda b: (setattr(b, "picture", "Something else entirely"), setattr(b, "image", None)))
    monkeypatch.setattr(cli, "make_image_backend", lambda project: Broken())
    runner.invoke(app, ["images", "-p", str(done)])
    st = story_status(load(done))
    assert st.images_picked < st.images_total and st.next_command == "acs story images"
    monkeypatch.setattr(cli, "make_image_backend", lambda project: FakeBackend())
    run("images", "-p", str(done))
    st = story_status(load(done))
    assert st.images_picked == st.images_total and st.next_command == "acs story render"


def test_report_time_totals_and_takes_per_beat(done):
    p = load(done)
    board = p.storyboard()
    img_beat = next(b for b in board.beats if b.kind == "image")
    folder = p.beat_images_dir(img_beat.id)
    first = p.records(folder, ImageTake)[0]
    p.write_record(folder, first.model_copy(update={"elapsed_s": 40.0}), first.take_id)
    p.write_record(folder, first.model_copy(update={"take_id": "i009", "outcome": "failed", "file": None,
                                                   "elapsed_s": 2.5}), "i009")
    image_total = sum(t.elapsed_s or 0 for b in board.beats if b.kind == "image"
                      for t in p.records(p.beat_images_dir(b.id), ImageTake))
    voice_total = 0.0
    for b in board.beats:
        for n in range(1, len(b.lines) + 1):
            ld = p.line_dir(b.id, n)
            for t in p.records(ld, LineTake):
                p.write_record(ld, t.model_copy(update={"elapsed_s": 1.25}), t.take_id)
                voice_total += 1.25
    text = write_report(p, None).read_text(encoding="utf-8")
    assert f"- Image time: {image_total:.1f}s" in text and image_total >= 42.5
    assert f"- Voice time: {voice_total:.1f}s" in text and voice_total > 0
    assert "| beat | kind | duration | takes | image | lines |" in text
    n_img = len(p.records(folder, ImageTake))
    n_voice = sum(len(p.records(p.line_dir(img_beat.id, n), LineTake)) for n in range(1, len(img_beat.lines) + 1))
    assert f"| {img_beat.id} | image | " in text
    row = next(l for l in text.splitlines() if l.startswith(f"| {img_beat.id} |"))
    assert f"{n_img} image, {n_voice} voice" in row


def test_report_time_totals_without_timings(make_story):
    from storykit.models import Beat, Storyboard
    p = make_story(voice={"engine": "kokoro"})
    p.save_storyboard(Storyboard(script_hash="h", beats=[Beat(id="b001", kind="image", picture="x", hold=2.0)]))
    text = write_report(p, None).read_text(encoding="utf-8")
    assert "- Image time: 0.0s" in text and "- Voice time: 0.0s" in text
    assert "0 image, 0 voice" in text


def test_status_explains_script_changes(done):
    out = " ".join(run("status", "-p", str(done)).output.split())
    assert "acs story board re-storyboards" not in out
    (done / "script.md").write_text(SCRIPT + "\nAn extra sentence here.\n", encoding="utf-8")
    out = " ".join(run("status", "-p", str(done)).output.split())
    assert "script.md changed since the storyboard was made" in out
    assert "acs story board re-storyboards it (keeps unchanged pictures and lines)" in out
    assert "next: acs story board -p " in out


def test_report_music_section_and_stale(voiced):
    d = voiced
    set_story_fields(d, sound={"enabled": False})  # this test is about music
    st = story_status(load(d))
    assert (st.music_enabled, st.music_total, st.music_picked) == (True, 2, 0)
    assert st.next_command == "acs story music"
    run("music", "-p", str(d))
    run("approve", "music", "c01", "m001", "-p", str(d))
    run("approve", "music", "c02", "m001", "-p", str(d))
    st = story_status(load(d))
    assert st.music_picked == 2 and st.next_command == "acs story images"
    plan = yaml.safe_load((d / "music.yaml").read_text())
    plan["cues"][0]["tags"] = "changed tags"
    (d / "music.yaml").write_text(yaml.safe_dump(plan))
    st = story_status(load(d))
    assert st.music_stale == ["c01"] and st.next_command == "acs story music"
    run("music", "--cue", "c01", "-p", str(d))
    run("approve", "music", "c01", "m002", "-p", str(d))
    text = write_report(load(d), None).read_text()
    assert "## Music" in text and "generated" in text and "m002" in text and "bed -24 LUFS" in text
    (d / "music" / "c02").mkdir(exist_ok=True)
    (d / "music" / "c02" / "own.wav").write_bytes(b"x")
    assert "own file" in write_report(load(d), None).read_text()


def test_status_music_disabled_unchanged(boarded):
    st = story_status(load(boarded))
    assert st.music_total == 0 and st.next_command != "acs story music"


def test_contact_sheet_uses_card_info(done, monkeypatch):
    from storykit import report
    p = load(done)
    seen = []
    real = report.card_info
    monkeypatch.setattr(report, "card_info", lambda beats: seen.append([b.id for b, _ in beats]) or real(beats))
    write_contact_sheet(p, None)
    assert seen == [[b.id for b in p.storyboard().beats]]


def test_next_command_after_a_script_edit_is_board(boarded2):
    from storykit.project import StoryProject
    from storykit.report import story_status
    (boarded2 / "script.md").write_text((boarded2 / "script.md").read_text() + "\nMore.\n")
    st = story_status(StoryProject.load(boarded2))
    assert st.script_changed and st.next_command == "acs story board" and not st.reboard_pending
