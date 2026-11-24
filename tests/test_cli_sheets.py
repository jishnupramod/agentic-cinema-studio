from __future__ import annotations

import shutil

from typer.testing import CliRunner

from filmkit.cli import app

runner = CliRunner()


def run(*args, env=None):
    e = {"FILMKIT_FAKE": "1", "FILMKIT_FAKE_BRAIN": "1"}
    e.update(env or {})
    return runner.invoke(app, [str(a) for a in args], env=e)


def _flat(r):
    return " ".join(r.output.split())


def _bare(make_project):
    root = make_project()
    for rel in ("characters/tom", "locations/lighthouse"):
        shutil.rmtree(root / "bible" / rel / "refs")
    return root


def test_draw_status_approve_end_to_end(make_project):
    root = _bare(make_project)
    r = run("sheets", "draw", "-p", root, "--seed", "5")
    assert r.exit_code == 0, r.output
    assert "brain: fake" in r.output
    assert (root / "export/sheets.png").is_file()
    report = (root / "export/sheets_report.md").read_text()
    assert "## character tom — recommended s001" in report and "## location lighthouse — recommended s001" in report
    assert len(list((root / "bible/characters/tom/sheets").glob("s*.png"))) == 4

    r = run("sheets", "status", "-p", root)
    assert r.exit_code == 0 and "s001" in r.output

    r = run("sheets", "approve", "--recommended", "-p", root)
    assert r.exit_code == 0, r.output
    assert (root / "bible/characters/tom/refs/00_sheet.png").is_file()
    assert (root / "bible/locations/lighthouse/refs/00_sheet.png").is_file()
    assert run("validate", "-p", root).exit_code == 0


def test_draw_with_nothing_to_do(make_project):
    r = run("sheets", "draw", "-p", make_project())
    assert r.exit_code == 0 and "every character and location in use has a reference image" in _flat(r)


def test_draw_unknown_id_fails_cleanly(make_project):
    r = run("sheets", "draw", "nobody", "-p", make_project())
    assert r.exit_code == 2 and "unknown character or location 'nobody'" in _flat(r)


def test_draw_exits_1_when_a_subject_failed(make_project, monkeypatch):
    from filmkit import cli
    from filmkit.backends.fake import FakeBackend

    root = _bare(make_project)
    (root / "film.yaml").write_text((root / "film.yaml").read_text() + "sheets:\n  candidates: 1\n")
    monkeypatch.setattr(cli, "make_backend", lambda project: FakeBackend(fail_stems={"tom/s001"}))
    r = run("sheets", "draw", "tom", "-p", root)
    assert r.exit_code == 1
    assert "## character tom — failed" in (root / "export/sheets_report.md").read_text()


def test_approve_one_take_and_stale_warning(make_project):
    root = make_project()
    shutil.rmtree(root / "bible/locations/lighthouse/refs")      # a location without refs still allows keyframes
    assert run("sheets", "draw", "lighthouse", "-p", root).exit_code == 0
    assert run("keyframes", "s01_sh01", "-p", root).exit_code == 0        # a keyframe drawn before the sheet
    r = run("sheets", "approve", "lighthouse", "s002", "-p", root)
    assert r.exit_code == 0, r.output
    assert "approved s002" in _flat(r) and "s01_sh01 has keyframes drawn" in _flat(r)
    assert (root / "bible/locations/lighthouse/refs/00_sheet.png").is_file()


def test_approve_usage_errors(make_project):
    root = _bare(make_project)
    assert run("sheets", "approve", "tom", "-p", root).exit_code == 2
    r = run("sheets", "approve", "--recommended", "s001", "-p", root)
    assert r.exit_code == 2 and "drop --recommended" in _flat(r)
    r = run("sheets", "approve", "tom", "s001", "-p", root)
    assert r.exit_code == 2 and "acs film sheets draw tom" in _flat(r)


def test_draw_again_reports_waiting_recommendations_and_draws_nothing(make_project):
    root = _bare(make_project)
    assert run("sheets", "draw", "-p", root).exit_code == 0
    calls = len(list((root / "bible/characters/tom/sheets").glob("s*.png")))
    (root / "export/sheets.png").unlink()
    r = run("sheets", "draw", "-p", root)
    assert r.exit_code == 0, r.output
    assert "recommendation s001 is waiting" in _flat(r) and "acs film sheets approve tom s001" in _flat(r)
    assert "every character and location in use" not in _flat(r)
    assert not (root / "export/sheets.png").exists()
    assert len(list((root / "bible/characters/tom/sheets").glob("s*.png"))) == calls


def test_draw_with_no_shot_using_anything(make_project):
    root = make_project()
    (root / "shots.yaml").write_text("[]\n")
    r = run("sheets", "draw", "-p", root)
    assert r.exit_code == 0
    assert "no shot uses a character or location yet — run acs film breakdown, or name ids to draw" in _flat(r)
    assert "every character and location in use" not in _flat(r)


def test_contact_sheet_write_error_is_a_clean_failure(make_project, monkeypatch):
    from filmkit import cli_sheets

    def boom(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(cli_sheets, "write_sheets_contact", boom)
    r = run("sheets", "draw", "tom", "-p", _bare(make_project))
    assert r.exit_code == 2 and "could not write" in _flat(r) and "disk full" in _flat(r)
    assert not isinstance(r.exception, OSError)


def test_approve_write_error_is_a_clean_failure(make_project, monkeypatch):
    from filmkit import cli_sheets

    root = _bare(make_project)
    assert run("sheets", "draw", "tom", "-p", root).exit_code == 0

    def boom(*a, **k):
        raise OSError("read-only volume")

    monkeypatch.setattr(cli_sheets, "approve_sheet", boom)
    r = run("sheets", "approve", "tom", "s001", "-p", root)
    assert r.exit_code == 2 and "could not write" in _flat(r) and "read-only volume" in _flat(r)
