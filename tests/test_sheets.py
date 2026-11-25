from __future__ import annotations

import json
import shutil
from dataclasses import replace

import pytest
import yaml
from PIL import Image

from filmkit import sheets as sh
from filmkit.backends.fake import FakeBackend
from filmkit.brain import BrainError
from filmkit.brain.sheet_pick import FakeSheetPicker, SheetPick
from filmkit.models import TakeRecord
from filmkit.project import Project
from filmkit.sheets import Subject

TOM, MIRA, LIGHTHOUSE = Subject("character", "tom"), Subject("character", "mira"), Subject("location", "lighthouse")
QUIET = lambda _m: None


def _strip_refs(root, *rels):
    for rel in rels:
        shutil.rmtree(root / "bible" / rel / "refs")


def _add_character(root, cid, tokens="a stranger", description=""):
    d = root / "bible/characters" / cid
    d.mkdir(parents=True)
    (d / "character.yaml").write_text(yaml.safe_dump({"name": cid.title(), "description": description,
                                                      "tokens": tokens}))


def _add_location(root, lid, tokens="a quiet place"):
    d = root / "bible/locations" / lid
    d.mkdir(parents=True)
    (d / "location.yaml").write_text(yaml.safe_dump({"name": lid.title(), "tokens": tokens}))


def _add_shot(root, **shot):
    shots = yaml.safe_load((root / "shots.yaml").read_text())
    shots.append({"scene": "s09", "duration": 1, "action": "x", **shot})
    (root / "shots.yaml").write_text(yaml.safe_dump(shots, sort_keys=False))


# --- targets ---------------------------------------------------------------

def test_default_targets_are_used_subjects_without_refs_characters_first(make_project):
    root = make_project()
    _strip_refs(root, "characters/tom", "locations/lighthouse")
    _add_character(root, "ghost")                       # unused and without refs: not a target
    p = Project.load(root)
    assert sh.targets(p, None) == [TOM, LIGHTHOUSE]


def test_default_targets_skip_ids_missing_from_the_bible(make_project):
    root = make_project()
    _add_shot(root, id="s09_sh01", characters=["zed"], location="nowhere")
    assert sh.targets(Project.load(root), None) == []


def test_named_ids_are_targets_even_with_refs_and_deduplicated(make_project):
    p = Project.load(make_project())
    assert sh.targets(p, ["lighthouse", "mira", "mira"]) == [LIGHTHOUSE, MIRA]


def test_shared_id_needs_a_prefix(make_project):
    root = make_project()
    _add_location(root, "mira")
    p = Project.load(root)
    with pytest.raises(sh.SheetError, match="write character:mira or location:mira"):
        sh.targets(p, ["mira"])
    assert sh.targets(p, ["location:mira", "character:mira"]) == [Subject("location", "mira"), MIRA]
    assert sh.cli_arg(p, MIRA) == "character:mira" and sh.cli_arg(p, TOM) == "tom"


def test_unknown_ids_and_kinds_are_refused(make_project):
    p = Project.load(make_project())
    with pytest.raises(sh.SheetError, match="unknown character or location 'nobody'"):
        sh.targets(p, ["nobody"])
    with pytest.raises(sh.SheetError, match="unknown location 'tom'"):
        sh.targets(p, ["location:tom"])
    with pytest.raises(sh.SheetError, match="unknown kind 'prop'"):
        sh.targets(p, ["prop:lamp"])


# --- prompts ---------------------------------------------------------------

def test_character_prompt_uses_tokens_and_leaves_the_name_out(make_project):
    p = Project.load(make_project())
    assert sh.sheet_prompt(p, MIRA) == (
        "flat 2D animation, bold outlines. Reference drawings of one character: Mira, girl with red scarf. "
        "Full-body front view and three-quarter view side by side, plus a head-and-shoulders close-up, on a plain "
        "light-grey background, even lighting, no text, no lettering, no labels.")


def test_character_prompt_ignores_description_and_takes_override(make_project):
    root = make_project()
    _add_character(root, "ines", tokens="woman in her 20s, yellow oilskin", description="Young fisherwoman, captain")
    p = Project.load(root)
    ines = Subject("character", "ines")
    assert "one character: woman in her 20s, yellow oilskin. Full-body" in sh.sheet_prompt(p, ines)
    assert "Fisherwoman" not in sh.sheet_prompt(p, ines) and "Ines" not in sh.sheet_prompt(p, ines)
    assert "one character: a woman, 1.8 m tall. Full-body" in sh.sheet_prompt(p, ines, "a woman, 1.8 m tall")
    assert sh.picker_subject(p, ines).description == "woman in her 20s, yellow oilskin"


def test_location_prompt_and_negative(make_project):
    p = Project.load(make_project())
    assert sh.sheet_prompt(p, LIGHTHOUSE) == (
        "flat 2D animation, bold outlines. Wide establishing view: inside a stone lighthouse. "
        "No people, no text, no lettering.")
    assert sh.sheet_prompt(p, LIGHTHOUSE, "a round stone room") == (
        "flat 2D animation, bold outlines. Wide establishing view: a round stone room. "
        "No people, no text, no lettering.")
    assert sh.sheet_negative(p) == "photo, blurry, checkerboard, transparency grid"
    p.style.negative = ""
    assert sh.sheet_negative(p) == "checkerboard, transparency grid"


def test_picker_subject(make_project):
    p = Project.load(make_project())
    s = sh.picker_subject(p, LIGHTHOUSE)
    assert (s.id, s.kind, s.name, s.description, s.title, s.style) == (
        "lighthouse", "place", "Lighthouse", "inside a stone lighthouse", "Test Film", "flat 2D animation, bold outlines")
    assert sh.picker_subject(p, MIRA, "a girl").description == "a girl"
    assert sh.picker_subject(p, MIRA).kind == "character"


# --- drawing ---------------------------------------------------------------

def test_draw_round_records_and_numbers_after_existing_files(make_project):
    root = make_project()
    _strip_refs(root, "characters/tom")
    p = Project.load(root)
    folder = sh.sheets_dir(p, TOM)
    folder.mkdir(parents=True)
    (folder / "s004.png").write_bytes(b"orphan")
    be = FakeBackend()
    recs = sh.draw_round(p, be, TOM, info=be.template_info("fake_image"), count=2, seeds=iter([7, 8]), log=QUIET)
    assert [r.take_id for r in recs] == ["s005", "s006"]
    saved = sh.list_records(p, TOM)
    assert [r.take_id for r in saved] == ["s005", "s006"]
    r = saved[0]
    assert (r.outcome, r.file, r.seed, r.round, r.subject, r.subject_id) == ("ok", "s005.png", 7, 1, "character", "tom")
    assert (r.width, r.height) == p.film.keyframe_size() and r.template == "fake_image" and r.backend == "fake"
    assert r.refs == ["bible/style/style1.png"] and be.calls[0].refs == [root / "bible/style/style1.png"]
    assert be.calls[0].negative == "photo, blurry, checkerboard, transparency grid"
    assert be.calls[0].out_dir == folder and (folder / "s005.png").is_file()


def test_draw_round_records_a_failed_candidate_and_goes_on(make_project):
    p = Project.load(make_project())
    be = FakeBackend(fail_stems={"tom/s001"})
    recs = sh.draw_round(p, be, TOM, info=be.template_info("fake_image"), count=2, seeds=iter([1, 2]), log=QUIET)
    assert [(r.outcome, r.file) for r in recs] == [("failed", None), ("ok", "s002.png")]
    assert "injected failure" in recs[0].error


def test_draw_round_with_override_records_round_two(make_project):
    p = Project.load(make_project())
    be = FakeBackend()
    [r] = sh.draw_round(p, be, LIGHTHOUSE, info=be.template_info("fake_image"), count=1, seeds=iter([3]),
                        round_no=2, override="a round stone room", log=QUIET)
    assert r.round == 2 and r.description_override == "a round stone room" and "a round stone room" in r.prompt


def test_template_without_refs_draws_without_style_reference(make_project):
    class NoRefs(FakeBackend):
        def template_info(self, template):
            return replace(super().template_info(template), max_refs=0)

    p = Project.load(make_project())
    be = NoRefs()
    [r] = sh.draw_round(p, be, TOM, info=be.template_info("fake_image"), count=1, seeds=iter([1]), log=QUIET)
    assert r.refs == [] and be.calls[0].refs == []


def test_seed_stream():
    s = sh.seed_stream(100)
    assert [next(s) for _ in range(3)] == [100, 101, 102]
    r = sh.seed_stream(None)
    assert all(0 <= next(r) < 2 ** 32 for _ in range(5))


def test_prepare_rejects_a_video_keyframe_template(make_project):
    p = Project.load(make_project())
    p.film.keyframe_template = "fake_video"
    with pytest.raises(sh.PreflightError, match="expected 'image'"):
        sh.prepare(p, FakeBackend())


# --- whole run ---

class ScriptedPicker:
    name = "scripted"

    def __init__(self, *replies):
        self.replies, self.calls = list(replies), []

    def pick(self, subject, candidates):
        self.calls.append((subject, [tid for tid, _ in candidates]))
        reply = self.replies.pop(0) if self.replies else SheetPick(candidates[0][0], "default")
        if isinstance(reply, Exception):
            raise reply
        return reply


def _two_targets(make_project, candidates=2):
    root = make_project()
    _strip_refs(root, "characters/tom", "locations/lighthouse")
    p = Project.load(root)
    p.film.sheets.candidates = candidates
    return p


def test_draw_sheets_recommends_and_writes_pick(make_project):
    p = _two_targets(make_project)
    result = sh.draw_sheets(p, FakeBackend(), FakeSheetPicker(), log=QUIET)
    assert [(o.subject, o.drawn, o.status, o.take_id) for o in result.outcomes] == [
        (TOM, ["s001", "s002"], "recommended", "s001"), (LIGHTHOUSE, ["s001", "s002"], "recommended", "s001")]
    assert result.ok
    pick = sh.read_pick(p, TOM)
    assert (pick.status, pick.take_id, pick.reason, pick.candidates, pick.round) == (
        "recommended", "s001", "fake pick", ["s001", "s002"], 1)


def test_none_with_rewrite_draws_one_more_round_with_the_rewrite(make_project):
    p = _two_targets(make_project)
    result = sh.draw_sheets(p, FakeBackend(), FakeSheetPicker({"tom"}), ["tom"], log=QUIET)
    [o] = result.outcomes
    assert o.drawn == ["s001", "s002", "s003", "s004"] and (o.status, o.take_id) == ("recommended", "s003")
    assert o.rewrite == "Tom, tall boy in green coat (literal)"
    recs = sh.list_records(p, TOM)
    assert [r.round for r in recs] == [1, 1, 2, 2]
    assert recs[2].description_override == o.rewrite and o.rewrite in recs[2].prompt
    pick = sh.read_pick(p, TOM)
    assert (pick.round, pick.candidates) == (2, ["s003", "s004"])
    assert p.characters["tom"].tokens == "Tom, tall boy in green coat"      # the bible is untouched


def test_never_a_third_round(make_project):
    p = _two_targets(make_project)
    picker = ScriptedPicker(SheetPick(None, "wrong", "rewrite one"), SheetPick(None, "still wrong", "rewrite two"))
    [o] = sh.draw_sheets(p, FakeBackend(), picker, ["tom"], log=QUIET).outcomes
    assert len(o.drawn) == 4 and o.status == "needs_you" and o.take_id is None
    assert (o.reason, o.rewrite) == ("still wrong", "rewrite two")
    assert [c[1] for c in picker.calls] == [["s001", "s002"], ["s003", "s004"]]
    assert picker.calls[1][0].description == "rewrite one"


def test_none_without_rewrite_stops_after_round_one(make_project):
    p = _two_targets(make_project)
    [o] = sh.draw_sheets(p, FakeBackend(), ScriptedPicker(SheetPick(None, "all bad", "")), ["tom"],
                         log=QUIET).outcomes
    assert o.drawn == ["s001", "s002"] and o.status == "needs_you" and o.rewrite == ""


def test_brain_error_marks_unreviewed_and_the_run_goes_on(make_project):
    p = _two_targets(make_project)
    picker = ScriptedPicker(BrainError("usage_limit", "quota reached"))
    result = sh.draw_sheets(p, FakeBackend(), picker, log=QUIET)
    assert [o.status for o in result.outcomes] == ["unreviewed", "recommended"]
    assert "quota reached" in result.outcomes[0].reason and result.ok
    assert sh.read_pick(p, TOM).status == "unreviewed"


def test_all_candidates_failing_is_failed_without_asking_the_brain(make_project):
    p = _two_targets(make_project)
    picker = ScriptedPicker()
    result = sh.draw_sheets(p, FakeBackend(fail_stems={"tom/s001", "tom/s002"}), picker, log=QUIET)
    o = result.outcomes[0]
    assert (o.status, o.failed, o.take_id) == ("failed", 2, None) and "injected failure" in o.reason
    assert [c[0].id for c in picker.calls] == ["lighthouse"] and not result.ok


def test_seeds_run_on_across_subjects(make_project):
    p = _two_targets(make_project)
    be = FakeBackend()
    sh.draw_sheets(p, be, FakeSheetPicker(), seed=100, log=QUIET)
    assert [j.seed for j in be.calls] == [100, 101, 102, 103]


def test_nothing_to_draw_touches_no_backend(make_project):
    root = make_project()
    (root / "shots.yaml").write_text("[]\n")
    be = FakeBackend()
    assert sh.draw_sheets(Project.load(root), be, FakeSheetPicker(), log=QUIET).outcomes == []
    assert be.calls == []


def test_unknown_id_is_refused_before_drawing(make_project):
    p = _two_targets(make_project)
    be = FakeBackend()
    with pytest.raises(sh.SheetError):
        sh.draw_sheets(p, be, FakeSheetPicker(), ["tom", "nobody"], log=QUIET)
    assert be.calls == []


# --- approving ---------------------------------------------------------------

def _drawn(make_project, candidates=2):
    p = _two_targets(make_project, candidates)
    sh.draw_sheets(p, FakeBackend(), FakeSheetPicker(), log=QUIET)
    return p


def test_approve_copies_to_00_sheet_and_records_it(make_project):
    p = _drawn(make_project)
    a = sh.approve_sheet(p, "tom", "s002")
    dest = p.root / "bible/characters/tom/refs/00_sheet.png"
    assert a.path == dest and a.take_id == "s002" and a.subject == TOM
    assert dest.read_bytes() == (sh.sheets_dir(p, TOM) / "s002.png").read_bytes()
    assert sh.read_approval(p, TOM).take_id == "s002"
    assert p.character_refs("tom")[0] == dest
    assert not list((p.root / "bible/characters/tom/refs").glob("*.tmp"))


def test_approve_keeps_other_refs_and_replaces_an_old_sheet_of_another_type(make_project):
    p = _drawn(make_project)
    refs = p.root / "bible/characters/tom/refs"
    refs.mkdir(exist_ok=True)
    (refs / "01_mine.png").write_bytes(b"mine")
    (refs / "00_sheet.jpg").write_bytes(b"old")
    sh.approve_sheet(p, "tom", "s001")
    assert sorted(f.name for f in refs.iterdir()) == ["00_sheet.png", "01_mine.png"]


def test_approve_refuses_unknown_failed_and_missing_takes(make_project):
    p = _two_targets(make_project)
    sh.draw_sheets(p, FakeBackend(fail_stems={"tom/s001"}), FakeSheetPicker(), log=QUIET)
    with pytest.raises(sh.SheetError, match="no sheet candidate 's009'.*acs film sheets draw tom"):
        sh.approve_sheet(p, "tom", "s009")
    with pytest.raises(sh.SheetError, match="s001 failed to draw"):
        sh.approve_sheet(p, "tom", "s001")
    (sh.sheets_dir(p, TOM) / "s002.png").unlink()
    with pytest.raises(sh.SheetError, match="sheet file missing"):
        sh.approve_sheet(p, "tom", "s002")


def _keyframe_take(p, shot_id, take_id="k001"):
    d = p.take_dir(shot_id, "keyframe")
    (d / f"{take_id}.png").write_bytes(b"x")
    p.write_take(TakeRecord(take_id=take_id, shot_id=shot_id, outcome="ok", file=f"{take_id}.png"))


def test_stale_keyframes_are_listed_and_shots_untouched(make_project):
    p = _drawn(make_project)
    _keyframe_take(p, "s01_sh02")
    p.update_shot("s01_sh02", lambda s: setattr(s.approved, "keyframe", "k001"))
    before = (p.root / "shots.yaml").read_text()
    a = sh.approve_sheet(p, "tom", "s001")
    assert a.stale == ["s01_sh02 has keyframes drawn before this sheet (approved k001) — redo them if they no "
                       "longer match"]
    assert (p.root / "shots.yaml").read_text() == before


def test_stale_check_creates_no_take_folders(make_project):
    p = _drawn(make_project)
    assert sh.approve_sheet(p, "lighthouse", "s001").stale == []
    assert not (p.root / "takes").exists()


def test_approve_recommended(make_project):
    p = _drawn(make_project)
    r = sh.approve_recommended(p)
    assert [(a.subject, a.take_id) for a in r.approved] == [(TOM, "s001"), (LIGHTHOUSE, "s001")]
    again = sh.approve_recommended(p)
    assert again.approved == [] and [(s, why) for s, why in again.skipped] == [
        (TOM, "s001 is already approved"), (LIGHTHOUSE, "s001 is already approved")]


def test_approve_recommended_skips_ids_without_a_usable_pick(make_project):
    p = _two_targets(make_project)
    sh.draw_sheets(p, FakeBackend(), ScriptedPicker(SheetPick(None, "all bad", "")), ["tom"], log=QUIET)
    r = sh.approve_recommended(p, ["tom", "mira"])
    assert r.approved == []
    assert r.skipped == [(TOM, "no recommended take (needs_you): all bad"),
                         (MIRA, "no recommendation — run acs film sheets draw mira")]


def test_status_rows(make_project):
    p = _drawn(make_project)
    sh.approve_sheet(p, "tom", "s002")
    rows = {r.subject: r for r in sh.status_rows(p)}
    assert list(rows) == [MIRA, TOM, LIGHTHOUSE]
    assert (rows[TOM].used_by, rows[TOM].refs, rows[TOM].candidates, rows[TOM].recommended,
            rows[TOM].approved) == (2, 1, 2, "s001", "s002")
    assert (rows[MIRA].candidates, rows[MIRA].recommended, rows[MIRA].approved) == (0, "-", "-")
    assert rows[LIGHTHOUSE].used_by == 1 and rows[LIGHTHOUSE].refs == 0


# --- final review fixes -------------------------------------------------------

def test_approve_over_an_uppercase_extension_keeps_the_new_sheet(make_project):
    p = _drawn(make_project)
    refs = p.root / "bible/characters/tom/refs"
    refs.mkdir(exist_ok=True)
    (refs / "00_sheet.PNG").write_bytes(b"old")
    sh.approve_sheet(p, "tom", "s002")
    sheets = [f for f in refs.iterdir() if f.name.lower().startswith("00_sheet")]
    assert len(sheets) == 1
    assert sheets[0].read_bytes() == (sh.sheets_dir(p, TOM) / "s002.png").read_bytes()


def test_approve_keeps_a_user_file_that_only_looks_like_a_sheet(make_project):
    p = _drawn(make_project)
    refs = p.root / "bible/characters/tom/refs"
    refs.mkdir(exist_ok=True)
    (refs / "00_sheet.bak.png").write_bytes(b"mine")
    (refs / "00_sheet.jpg").write_bytes(b"old")
    sh.approve_sheet(p, "tom", "s001")
    assert sorted(f.name for f in refs.iterdir()) == ["00_sheet.bak.png", "00_sheet.png"]


def _set_times(p, subject, *, created, approved):
    pick = sh.read_pick(p, subject)
    sh.write_pick(p, subject, pick.model_copy(update={"created": created}))
    ap = sh.read_approval(p, subject)
    sh.atomic_write_text(sh.sheets_dir(p, subject) / "approved.json",
                         ap.model_copy(update={"approved": approved}).model_dump_json(indent=2))


def test_approve_recommended_without_ids_keeps_a_later_hand_choice(make_project):
    p = _drawn(make_project)
    sh.approve_sheet(p, "tom", "s002")                       # the pick is s001
    _set_times(p, TOM, created="2026-10-01T10:00:00+00:00", approved="2026-10-01T11:00:00+00:00")
    r = sh.approve_recommended(p)
    assert [(a.subject, a.take_id) for a in r.approved] == [(LIGHTHOUSE, "s001")]
    assert r.skipped == [(TOM, "you approved s002 after this recommendation — to use it anyway: "
                               "acs film sheets approve tom s001")]
    assert sh.read_approval(p, TOM).take_id == "s002"


def test_approve_recommended_with_named_ids_applies_the_pick_anyway(make_project):
    p = _drawn(make_project)
    sh.approve_sheet(p, "tom", "s002")
    _set_times(p, TOM, created="2026-10-01T10:00:00+00:00", approved="2026-10-01T11:00:00+00:00")
    r = sh.approve_recommended(p, ["tom"])
    assert [(a.subject, a.take_id) for a in r.approved] == [(TOM, "s001")]


def test_approve_recommended_applies_a_pick_newer_than_the_hand_choice(make_project):
    p = _drawn(make_project)
    sh.approve_sheet(p, "tom", "s002")
    _set_times(p, TOM, created="2026-10-01T12:00:00+00:00", approved="2026-10-01T11:00:00+00:00")
    assert (TOM, "s001") in [(a.subject, a.take_id) for a in sh.approve_recommended(p).approved]


def test_approve_recommended_treats_equal_timestamps_as_not_newer(make_project):
    p = _drawn(make_project)
    sh.approve_sheet(p, "tom", "s002")
    _set_times(p, TOM, created="2026-10-01T10:00:00+00:00", approved="2026-10-01T10:00:00+00:00")
    assert (TOM, "s001") in [(a.subject, a.take_id) for a in sh.approve_recommended(p).approved]


def test_redraw_without_ids_skips_a_waiting_recommendation(make_project):
    p = _two_targets(make_project)
    sh.draw_sheets(p, FakeBackend(), FakeSheetPicker(), log=QUIET)
    be = FakeBackend()
    r = sh.draw_sheets(p, be, FakeSheetPicker(), log=QUIET)
    assert be.calls == [] and r.outcomes == []
    assert r.skipped == [(TOM, "recommendation s001 is waiting — approve it (acs film sheets approve tom s001) "
                               "or name the id to redraw"),
                         (LIGHTHOUSE, "recommendation s001 is waiting — approve it (acs film sheets approve "
                                      "lighthouse s001) or name the id to redraw")]


def test_redraw_without_ids_redraws_other_statuses_and_named_ids_always(make_project):
    p = _two_targets(make_project, 1)
    sh.draw_sheets(p, FakeBackend(), ScriptedPicker(SheetPick(None, "bad", ""), SheetPick("s001", "ok")), log=QUIET)
    r = sh.draw_sheets(p, FakeBackend(), FakeSheetPicker(), log=QUIET)      # tom needs_you, lighthouse waiting
    assert [o.subject for o in r.outcomes] == [TOM] and [s for s, _ in r.skipped] == [LIGHTHOUSE]
    r = sh.draw_sheets(p, FakeBackend(), FakeSheetPicker(), ["lighthouse"], log=QUIET)
    assert [o.subject for o in r.outcomes] == [LIGHTHOUSE] and r.skipped == []


def test_approve_recommended_goes_on_past_a_bad_subject(make_project):
    p = _drawn(make_project)
    (sh.sheets_dir(p, TOM) / "s001.png").unlink()
    r = sh.approve_recommended(p)
    assert [(a.subject, a.take_id) for a in r.approved] == [(LIGHTHOUSE, "s001")]
    assert len(r.skipped) == 1 and r.skipped[0][0] == TOM and "sheet file missing" in r.skipped[0][1]


def test_corrupt_candidate_is_marked_failed_and_the_round_goes_on(make_project):
    p = Project.load(make_project())

    class Garbage(FakeBackend):
        def generate_image(self, job):
            if job.stem == "s001":
                job.out_dir.mkdir(parents=True, exist_ok=True)
                out = job.out_dir / "s001.png"
                out.write_bytes(b"not an image")
                return [out]
            return super().generate_image(job)

    be = Garbage()
    recs = sh.draw_round(p, be, TOM, info=be.template_info("fake_image"), count=2, seeds=iter([1, 2]), log=QUIET)
    assert [(r.outcome, r.file) for r in recs] == [("failed", None), ("ok", "s002.png")]
    assert recs[0].error.startswith("unreadable image: ")


def test_approve_removes_a_dangling_old_sheet_link(make_project, tmp_path):
    p = _drawn(make_project)
    refs = p.root / "bible/characters/tom/refs"
    refs.mkdir(exist_ok=True)
    (refs / "00_sheet.jpg").symlink_to(tmp_path / "gone.jpg")      # points nowhere
    sh.approve_sheet(p, "tom", "s002")
    assert sorted(f.name for f in refs.iterdir() if f.name.startswith("00_sheet")) == ["00_sheet.png"]
