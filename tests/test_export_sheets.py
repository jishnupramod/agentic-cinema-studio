from __future__ import annotations

import shutil

from PIL import Image

from filmkit.backends.fake import FakeBackend
from filmkit.brain.sheet_pick import FakeSheetPicker, SheetPick
from filmkit.export.sheets import write_sheets_contact, write_sheets_report
from filmkit.project import Project
from filmkit import sheets as sh


class ScriptedPicker:
    name = "scripted"

    def __init__(self, *replies):
        self.replies = list(replies)

    def pick(self, subject, candidates):
        return self.replies.pop(0) if self.replies else SheetPick(candidates[0][0], "default")


def _run(make_project, picker, fail=()):
    root = make_project()
    for rel in ("characters/tom", "locations/lighthouse"):
        shutil.rmtree(root / "bible" / rel / "refs")
    p = Project.load(root)
    p.film.sheets.candidates = 3
    result = sh.draw_sheets(p, FakeBackend(fail_stems=set(fail)), picker, log=lambda m: None)
    return p, result.outcomes


def test_contact_sheet_has_a_row_per_subject_and_a_tile_per_candidate(make_project):
    p, outcomes = _run(make_project, FakeSheetPicker(), fail={"tom/s003"})
    path = write_sheets_contact(p, outcomes)
    assert path == p.root / "export/sheets.png"
    with Image.open(path) as img:
        w, h = img.size
    assert w >= 3 * 320 and h >= 2 * 180


def test_report_lists_status_reason_files_and_commands(make_project):
    p, outcomes = _run(make_project, ScriptedPicker(SheetPick(None, "drew two people", ""),
                                                    SheetPick("s002", "clean stonework")))
    path = write_sheets_report(p, outcomes, "brain: fake")
    text = path.read_text()
    assert path == p.root / "export/sheets_report.md"
    assert "brain: fake" in text
    assert "## character tom — needs_you" in text and "drew two people" in text
    assert "acs film sheets approve tom <take>" in text
    assert "## location lighthouse — recommended s002" in text and "clean stonework" in text
    assert "acs film sheets approve lighthouse s002" in text
    assert "bible/locations/lighthouse/sheets/s001.png" in text
    assert "acs film sheets approve --recommended" in text


def test_report_offers_the_rewrite_for_the_bible(make_project):
    p, outcomes = _run(make_project, FakeSheetPicker({"tom"}))
    text = write_sheets_report(p, outcomes, "brain: fake").read_text()
    assert "Tom, tall boy in green coat (literal)" in text
    assert "bible/characters/tom/character.yaml" in text and "`tokens`" in text


def test_report_explains_failed_and_unreviewed(make_project):
    from filmkit.brain import BrainError

    class Down:
        name = "down"

        def pick(self, subject, candidates):
            raise BrainError("not_logged_in", "please log in")

    p, outcomes = _run(make_project, Down(), fail={"tom/s001", "tom/s002", "tom/s003"})
    text = write_sheets_report(p, outcomes, "brain: 0 call(s)").read_text()
    assert "## character tom — failed" in text and "acs film sheets draw tom" in text
    assert "## location lighthouse — unreviewed" in text and "please log in" in text
    assert "export/sheets.png" in text
