"""Stage details and CLI leftovers speak in plain words: no file names, one source for the next step."""
import re

import yaml
from typer.testing import CliRunner

from storykit.cli import app
from storykit.project import StoryProject
from storykit.stages import stages

from .conftest import TWO_CHAPTERS, set_story_fields

runner = CliRunner()
FILE_NAME = re.compile(r"\.(yaml|md|mp4)\b|export/")


def run(*args, ok=True):
    r = runner.invoke(app, list(args))
    if ok:
        assert r.exit_code == 0, (args, r.output)
    return r


def fakes(monkeypatch):
    for v in ("FILMKIT_FAKE", "FILMKIT_FAKE_VOICE", "FILMKIT_FAKE_BRAIN"):
        monkeypatch.setenv(v, "1")


def check_details(d):
    for s in stages(StoryProject.load(d)):
        assert not FILE_NAME.search(s.detail), (s.id, s.detail)


def test_no_file_names_in_story_stage_details(tmp_path, monkeypatch):
    fakes(monkeypatch)
    d, src = tmp_path / "s", tmp_path / "src.md"
    src.write_text(TWO_CHAPTERS)
    brief = tmp_path / "b"
    run("new", str(brief), "--topic", "a topic")
    check_details(brief)                                   # write: no script yet
    (brief / "script.md").write_text("")
    check_details(brief)                                   # empty script
    (brief / "script.md").write_text(TWO_CHAPTERS)
    check_details(brief)                                   # script written
    assert stages(StoryProject.load(brief))[0].detail == "Script written"
    run("new", str(d), "--script", str(src), "--title", "The Fall")
    check_details(d)
    run("board", "-p", str(d))
    set_story_fields(d, music={"min_gen_s": 4, "margin_s": 9, "candidates": 1})
    check_details(d)
    run("cast", "--no-sheets", "--count", "1", "-p", str(d))
    check_details(d)
    p = StoryProject.load(d)
    for cid, e in p.cast().items():
        if e.kind != "place" and p.voice_dir(cid).is_dir():
            run("approve", "voice", cid, "a001", "-p", str(d))
    run("voice", "-p", str(d))
    check_details(d)
    run("music", "-p", str(d))
    check_details(d)
    from storykit.music import plan as music_plan
    for cue in music_plan.load_plan(StoryProject.load(d)).cues:
        run("approve", "music", cue.id, "m001", "-p", str(d))
    check_details(d)
    set_story_fields(d, sound={"enabled": False})
    run("images", "-p", str(d))
    check_details(d)
    by = {s.id: s for s in stages(StoryProject.load(d))}
    assert by["render"].detail == "No video yet"
    run("render", "-p", str(d))
    by = {s.id: s for s in stages(StoryProject.load(d))}
    assert by["render"].detail == "Video is up to date"
    assert by["export"].detail == "Not exported for Resolve yet"
    check_details(d)
    run("export", "-p", str(d))
    by = {s.id: s for s in stages(StoryProject.load(d))}
    assert by["export"].detail == "Exported for Resolve"
    check_details(d)
    run("publish", "-p", str(d))
    check_details(d)


def test_status_points_at_approve_music(tmp_path, monkeypatch):
    fakes(monkeypatch)
    d, src = tmp_path / "s", tmp_path / "src.md"
    src.write_text(TWO_CHAPTERS)
    run("new", str(d), "--script", str(src), "--title", "The Fall")
    run("board", "-p", str(d))
    set_story_fields(d, music={"min_gen_s": 4, "margin_s": 9, "candidates": 1}, sound={"enabled": False})
    run("cast", "--no-sheets", "--count", "1", "-p", str(d))
    p = StoryProject.load(d)
    for cid, e in p.cast().items():
        if e.kind != "place" and p.voice_dir(cid).is_dir():
            run("approve", "voice", cid, "a001", "-p", str(d))
    run("voice", "-p", str(d))
    run("music", "-p", str(d))
    out = run("status", "-p", str(d)).output
    nxt = [ln for ln in out.splitlines() if ln.startswith("next:")]
    assert len(nxt) == 1 and nxt[0].startswith("next: acs story approve music"), out


def test_new_title_from_topic(tmp_path):
    r = runner.invoke(app, ["new", str(tmp_path / "moon"), "--topic", "The first landing\nmore"])
    assert r.exit_code == 0, r.output
    assert StoryProject.load(tmp_path / "moon").story.title == "The first landing"
    long = "word " * 30
    runner.invoke(app, ["new", str(tmp_path / "long"), "--topic", long])
    t = StoryProject.load(tmp_path / "long").story.title
    assert len(t) <= 60 and t == t.strip() and t.split()[-1] == "word"
    src = tmp_path / "s.md"
    src.write_text("Hi.\n")
    runner.invoke(app, ["new", str(tmp_path / "my-tale"), "--script", str(src)])
    assert StoryProject.load(tmp_path / "my-tale").story.title == "My Tale"


def test_qwen3_story_yaml_has_no_voicestudio_fields(tmp_path):
    runner.invoke(app, ["new", str(tmp_path / "q"), "--topic", "x"])
    raw = yaml.safe_load((tmp_path / "q" / "story.yaml").read_text())
    assert "url" not in raw.get("voice", {}) and "effect_preset" not in raw.get("voice", {})
    v = StoryProject.load(tmp_path / "q").story.voice
    assert v.url == "http://127.0.0.1:3900" and v.effect_preset == "raw"


def test_no_visible_lock_files_left(tmp_path, monkeypatch):
    fakes(monkeypatch)
    d, src = tmp_path / "s", tmp_path / "src.md"
    src.write_text(TWO_CHAPTERS)
    run("new", str(d), "--script", str(src), "--title", "T")
    run("board", "-p", str(d))
    locks = list(d.glob("**/*.lock"))
    assert locks and all(f.name.startswith(".") for f in locks), locks


def test_auto_takes_p(tmp_path, monkeypatch):
    fakes(monkeypatch)
    src = tmp_path / "src.md"
    src.write_text(TWO_CHAPTERS)
    for name, args in (("a", lambda d: ["-p", str(d)]), ("b", lambda d: [str(d)])):
        d = tmp_path / name
        run("new", str(d), "--script", str(src), "--title", "T")
        r = run("auto", *args(d), "--preview")
        assert (d / "export").is_dir()
    h = run("auto", "--help").output
    assert "--project" in h and "DIRECTORY" not in h.upper().replace("PROJECT", "")


def test_approve_help_lists_all():
    out = run("approve", "--help").output.lower()
    for w in ("sheet", "voice", "music", "sound"):
        assert w in out
    assert "approve" in run("--help").output.lower()


def test_status_has_no_no_file_yet_lines(tmp_path, monkeypatch):
    fakes(monkeypatch)
    d, src = tmp_path / "s", tmp_path / "src.md"
    src.write_text(TWO_CHAPTERS)
    run("new", str(d), "--script", str(src), "--title", "T")
    run("board", "-p", str(d))
    out = run("status", "-p", str(d)).output
    assert "sound: no sound yet" in out
    assert not re.search(r"\bno \S+\.(yaml|md|mp4) yet", out)
