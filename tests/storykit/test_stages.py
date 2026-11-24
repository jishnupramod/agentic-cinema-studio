from __future__ import annotations

import os
import shutil
import time
from pathlib import Path

import pytest
import yaml
from typer.testing import CliRunner

from filmkit.stages import NextStep, Stage
from storykit.cli import app
from storykit.music import plan as music_plan
from storykit.project import StoryProject
from storykit.report import sound_cue_states, story_status
from storykit.stages import STORY_COMMANDS, next_step, stages

from .conftest import TWO_CHAPTERS, set_story_fields

runner = CliRunner()


def run(*args):
    r = runner.invoke(app, list(args))
    assert r.exit_code == 0, r.output
    return r


def load(d):
    return StoryProject.load(d)


def by_id(p) -> dict[str, Stage]:
    return {s.id: s for s in stages(p)}


def approve_music(d):
    for cue in music_plan.load_plan(load(d)).cues:
        run("approve", "music", cue.id, "m001", "-p", str(d))


def approve_cast(d):
    p = load(d)
    for cid, e in p.cast().items():
        if e.kind != "voice":
            run("approve", "sheet", cid, "s001", "-p", str(d))
        if e.kind != "place":
            run("approve", "voice", cid, "a001", "-p", str(d))


@pytest.fixture
def fakes(monkeypatch):
    for v in ("FILMKIT_FAKE", "FILMKIT_FAKE_VOICE", "FILMKIT_FAKE_BRAIN"):
        monkeypatch.setenv(v, "1")
    monkeypatch.delenv("FILMKIT_FAKE_BRAIN_FAIL", raising=False)


def test_stage_order_and_ids(make_story):
    p = make_story(script=TWO_CHAPTERS)
    assert [s.id for s in stages(p)] == ["write", "board", "cast", "voice", "music", "sound", "images",
                                         "render", "export", "publish"]


def test_topic_story_starts_with_write(make_story):
    p = make_story()
    p.brief_path.write_text("the fall of a fortress\n", encoding="utf-8")
    st = by_id(p)
    assert (st["write"].state, st["write"].command) == ("ready", "acs story write")
    assert st["board"].state == "blocked"
    assert next_step(p) == NextStep("write", "acs story write", st["write"].detail, False)


def test_script_story_starts_with_board(make_story):
    p = make_story(script=TWO_CHAPTERS)
    st = by_id(p)
    assert st["write"].state == "off"
    assert (st["board"].state, st["board"].command) == ("ready", "acs story board")
    assert next_step(p).stage == "board" and next_step(p).command == "acs story board"
    assert all(st[i].state == "blocked" and st[i].command is None
               for i in ("cast", "voice", "music", "sound", "images", "render", "export", "publish"))


def test_topic_story_with_script_has_write_done(make_story):
    p = make_story(script=TWO_CHAPTERS)
    p.brief_path.write_text("topic\n", encoding="utf-8")
    assert by_id(p)["write"].state == "done"


def test_no_brief_no_script_is_blocked_with_the_tools_message(make_story):
    p = make_story()
    st = by_id(p)
    assert st["write"].state == "off"
    assert st["board"].state == "blocked" and st["board"].detail == "No script yet"
    n = next_step(p)
    assert (n.stage, n.command, n.needs_you) == ("board", None, False)


def test_a_script_the_board_would_refuse_is_blocked(make_story):
    p = make_story(script="   \n")
    b = by_id(p)["board"]
    assert b.state == "blocked" and b.command is None and "empty" in b.detail
    p2 = make_story("bad", script="Hi.\n\n[x]\n")
    b2 = by_id(p2)["board"]
    assert b2.state == "blocked" and b2.command is None and "line 3" in b2.detail


def test_broken_cast_yaml_is_blocked_not_raised(boarded2):
    d = boarded2
    cid = next(iter(load(d).cast()))
    (d / "cast" / cid / "cast.yaml").write_text("kind: [1, 2\n", encoding="utf-8")
    p = load(d)
    st = by_id(p)
    assert st["cast"].state == "blocked" and st["cast"].command is None and "cast.yaml" in st["cast"].detail
    assert next_step(p).stage == "cast"


def test_boarded_script_is_done_and_changed_script_needs_force(boarded2):
    d = boarded2
    p = load(d)
    assert by_id(p)["board"].state == "done"
    (d / "script.md").write_text(TWO_CHAPTERS + "\nOne more sentence arrived.\n", encoding="utf-8")
    p = load(d)
    st = by_id(p)
    assert (st["board"].state, st["board"].command) == ("ready", "acs story board")
    assert st["cast"].state == "blocked"
    assert next_step(p).command == "acs story board" == story_status(p).next_command


def test_board_without_storyboard_but_with_takes_keeps_them(boarded2):
    d = boarded2
    (d / "beats" / "b001" / "images").mkdir(parents=True)
    (d / "beats" / "b001" / "images" / "i001.png").write_bytes(b"x")
    (d / "storyboard.yaml").unlink()
    st = by_id(load(d))
    assert (st["board"].state, st["board"].command) == ("ready", "acs story board")
    assert st["board"].detail == ("There is no storyboard but takes exist — they are kept in "
                                  "a beats.prev folder")


def test_cast_ready_then_needs_you_then_done(boarded2):
    d = boarded2
    st = by_id(load(d))
    assert (st["cast"].state, st["cast"].command) == ("ready", "acs story cast")
    assert st["voice"].state == "blocked" and st["images"].state == "blocked"
    run("cast", "--count", "1", "-p", str(d))
    p = load(d)
    st = by_id(p)
    assert st["cast"].state == "needs_you" and st["cast"].command is None
    assert "approve" in st["cast"].detail
    n = next_step(p)
    assert (n.stage, n.command, n.needs_you) == ("cast", None, True)
    approve_cast(d)
    p = load(d)
    assert by_id(p)["cast"].state == "done"
    assert by_id(p)["voice"].state == "ready" and next_step(p).command == "acs story voice"


def test_cast_with_only_sheets_waiting_is_needs_you_and_voices_unmade_is_ready(boarded2):
    d = boarded2
    run("cast", "--no-voices", "--count", "1", "-p", str(d))
    st = by_id(load(d))
    # sheets have candidates but voices have none yet: `acs story cast` still has work to do
    assert (st["cast"].state, st["cast"].command) == ("ready", "acs story cast")


def test_unknown_cast_id_in_a_beat_is_blocked(boarded2, fakes):
    d = boarded2
    run("cast", "--count", "1", "-p", str(d))
    approve_cast(d)
    board = yaml.safe_load((d / "storyboard.yaml").read_text(encoding="utf-8"))
    for b in board["beats"]:
        if b["kind"] == "image":
            b["cast"] = ["ghost"]
            break
    (d / "storyboard.yaml").write_text(yaml.safe_dump(board, sort_keys=False), encoding="utf-8")
    p = load(d)
    assert "ghost" in "".join(story_status(p).cast_missing)
    c = by_id(p)["cast"]
    assert c.state == "blocked" and "ghost" in c.detail and c.command is None


def test_progression_to_export(voiced, fakes):
    d = voiced
    p = load(d)
    st = by_id(p)
    assert st["voice"].state == "done"
    assert (st["music"].state, st["music"].command) == ("ready", "acs story music")
    assert next_step(p).command == "acs story music"
    run("music", "-p", str(d))
    p = load(d)
    st = by_id(p)
    assert (st["music"].state, st["music"].command) == ("needs_you", None)
    n = next_step(p)
    assert (n.stage, n.command, n.needs_you) == ("music", None, True)
    approve_music(d)
    p = load(d)
    st = by_id(p)
    assert st["music"].state == "done"
    assert (st["sound"].state, st["sound"].command) == ("ready", "acs story sound")
    before = st["sound"].detail
    run("sound", "-p", str(d))                       # drafts sound.yaml
    after = by_id(load(d))["sound"]
    assert (after.state, after.command) == ("ready", "acs story sound")
    # the studio's chain runs `acs story sound` again only because the detail moved on
    assert before == "No sound yet" and after.detail.startswith("0 of ") and after.detail != before
    run("sound", "-p", str(d))                       # makes the candidates
    p = load(d)
    assert by_id(p)["sound"].state == "needs_you" and next_step(p).stage == "sound"
    for cue, _state in sound_cue_states(p):
        run("approve", "sound", cue.id, "x001", "-p", str(d))
    st = by_id(load(d))
    assert st["sound"].state == "done"
    assert (st["images"].state, st["images"].command) == ("ready", "acs story images")
    assert st["render"].state == "blocked" and st["export"].state == "blocked"
    run("images", "-p", str(d))
    p = load(d)
    st = by_id(p)
    assert st["images"].state == "done"
    assert (st["render"].state, st["render"].command) == ("ready", "acs story render")
    assert st["export"].state == "blocked" and st["publish"].state == "blocked"
    run("render", "-p", str(d))
    p = load(d)
    st = by_id(p)
    assert st["render"].state == "done" and (st["export"].state, st["export"].command) == ("ready", "acs story export")
    assert (st["publish"].state, st["publish"].command) == ("ready", "acs story publish")
    run("export", "-p", str(d))
    p = load(d)
    assert by_id(p)["export"].state == "done"
    assert next_step(p).command == "acs story publish"
    run("publish", "-p", str(d))
    p = load(d)
    assert by_id(p)["publish"].state == "done"
    assert next_step(p) == NextStep(None, None, "all done", False)
    # an approval or setting change that only rewrites one of these files makes the render (and the kit) out of date
    for rel in ("music/picks.yaml", "sound/picks.yaml", "storyboard.yaml", "story.yaml"):
        time.sleep(0.05)
        os.utime(d / rel, None)
        st = by_id(load(d))
        assert st["render"].state == "ready", rel
        assert st["export"].state == "blocked" and st["publish"].state == "blocked"
        run("render", "-p", str(d))
        run("export", "-p", str(d))
        assert (by_id(load(d))["publish"].state, by_id(load(d))["publish"].detail) == (
            "ready", "the kit is out of date"), rel
        run("publish", "-p", str(d))
        assert next_step(load(d)).stage is None


def test_music_and_sound_off_when_disabled(voiced):
    d = voiced
    set_story_fields(d, music={"enabled": False}, sound={"enabled": False})
    st = by_id(load(d))
    assert st["music"].state == "off" and st["sound"].state == "off"
    assert next_step(load(d)).command == "acs story images"


def test_broken_sound_yaml_is_blocked(voiced):
    d = voiced
    set_story_fields(d, music={"enabled": False})
    (d / "sound.yaml").write_text("ambience: [1, 2\n", encoding="utf-8")
    s = by_id(load(d))["sound"]
    assert s.state == "blocked" and s.command is None and "sound.yaml" in s.detail
    assert story_status(load(d)).next_command == "acs story sound"      # divergence (c)


def test_broken_music_yaml_is_blocked(voiced):
    d = voiced
    (d / "music.yaml").write_text("cues: [1, 2\n", encoding="utf-8")
    s = by_id(load(d))["music"]
    assert s.state == "blocked" and s.command is None and "music.yaml" in s.detail
    assert story_status(load(d)).next_command == "acs story music"      # divergence (c)


def test_music_waits_for_voice(boarded2):
    st = by_id(load(boarded2))
    assert st["music"].state == "blocked" and st["sound"].state == "blocked"


def test_next_step_matches_story_status_up_to_render(voiced, fakes):
    d = voiced
    # Accepted mapping: next_step(p).command == story_status(p).next_command, except:
    #  - a stage that needs you (cast, music, sound candidates waiting): command None, needs_you True, and
    #    next_command == "storykit <stage id>".
    # Accepted divergences (error states where the command would only refuse; see test_accepted_divergences):
    #  (a) takes exist without a storyboard: stages and status both "acs story board", with a different detail;
    #  (b) no/empty/unparseable script: board blocked, status says board;
    #  (c) broken music.yaml/sound.yaml or plan problems: blocked, status names music/sound;
    #  (d) sound plan problems while cue picks are fresh: halts at sound, status moves on;
    #  (e) only unknown cast ids missing: cast blocked, status says cast.
    def check(expected_stage_cmd: str):
        p = load(d)
        n, s = next_step(p), story_status(p)
        assert s.next_command == expected_stage_cmd
        if n.needs_you:
            assert n.command is None and f"acs story {n.stage}" == s.next_command
        else:
            assert n.command == s.next_command

    check("acs story music")
    run("music", "-p", str(d))
    check("acs story music")                    # candidates made: music needs you, next_command still names music
    approve_music(d)
    check("acs story sound")
    run("sound", "-p", str(d))
    run("sound", "-p", str(d))
    check("acs story sound")                    # candidates made: sound needs you
    for cue, _state in sound_cue_states(load(d)):
        run("approve", "sound", cue.id, "x001", "-p", str(d))
    set_story_fields(d, sound={"enabled": False})
    check("acs story images")
    run("images", "-p", str(d))
    check("acs story render")


def test_next_step_matches_status_before_voice(tmp_path, boarded2, fakes):
    d = boarded2

    def check():
        p = load(d)
        n, s = next_step(p), story_status(p)
        if n.needs_you:
            assert n.command is None and f"acs story {n.stage}" == s.next_command
        else:
            assert n.command == s.next_command

    check()                                    # acs story cast
    run("cast", "--count", "1", "-p", str(d))
    check()                                    # needs_you cast; next_command still names cast
    approve_cast(d)
    check()                                    # acs story voice


def test_accepted_divergences(make_story, boarded2):
    # (b)
    for script in (None, "   \n", "Hi.\n\n[x]\n"):
        p = make_story(f"d{abs(hash(script))}", script=script)
        n = next_step(p)
        assert (n.stage, n.command) == ("board", None) and story_status(p).next_command == "acs story board"
    # (a)
    d = boarded2
    (d / "beats" / "b001" / "images").mkdir(parents=True)
    (d / "beats" / "b001" / "images" / "i001.png").write_bytes(b"x")
    (d / "storyboard.yaml").unlink()
    p = load(d)
    assert next_step(p).command == "acs story board" and story_status(p).next_command == "acs story board"


def test_fresh_stories_match_status(make_story):
    p = make_story()
    p.brief_path.write_text("topic\n", encoding="utf-8")
    assert next_step(p).command == story_status(p).next_command == "acs story write"
    p2 = make_story("two", script=TWO_CHAPTERS)
    assert next_step(p2).command == story_status(p2).next_command == "acs story board"


def test_every_emitted_command_is_listed(make_story, boarded2, fakes):
    seen: set[str] = set()

    def collect(p):
        seen.update(s.command for s in stages(p) if s.command)

    t = make_story("t")
    t.brief_path.write_text("topic\n", encoding="utf-8")
    collect(t)                                        # write
    collect(make_story("u", script=TWO_CHAPTERS))     # board
    d = boarded2
    collect(load(d))                                  # cast
    run("cast", "--count", "1", "-p", str(d))
    approve_cast(d)
    collect(load(d))                                  # voice
    run("voice", "-p", str(d))
    collect(load(d))                                  # music
    run("music", "-p", str(d))
    approve_music(d)
    collect(load(d))                                  # sound
    set_story_fields(d, sound={"enabled": False})
    collect(load(d))                                  # images
    run("images", "-p", str(d))
    collect(load(d))                                  # render
    run("render", "-p", str(d))
    collect(load(d))                                  # export
    (d / "script.md").write_text(TWO_CHAPTERS + "\nChanged.\n", encoding="utf-8")
    collect(load(d))                                  # board (script changed)
    assert seen == set(STORY_COMMANDS)


def _snapshot(root: Path) -> dict[str, float]:
    out = {}
    for path in sorted(root.rglob("*")):
        out[str(path.relative_to(root))] = path.stat().st_mtime_ns
    return out


@pytest.mark.parametrize("stage_of_story", ["fresh_topic", "fresh_script", "boarded", "casted", "voiced"])
def test_stages_never_write(stage_of_story, make_story, boarded2, voiced, fakes):
    if stage_of_story == "fresh_topic":
        p = make_story("a")
        p.brief_path.write_text("topic\n", encoding="utf-8")
    elif stage_of_story == "fresh_script":
        p = make_story("b", script=TWO_CHAPTERS)
    elif stage_of_story == "boarded":
        p = load(boarded2)
    elif stage_of_story == "casted":
        run("cast", "--count", "1", "-p", str(boarded2))
        p = load(boarded2)
    else:
        p = load(voiced)
    before = _snapshot(p.root)
    stages(p)
    next_step(p)
    assert _snapshot(p.root) == before


def test_board_stage_after_a_script_edit_and_an_interrupted_reboard(boarded2):
    from storykit.stages import STORY_COMMANDS, stages
    from storykit.project import StoryProject
    p = StoryProject.load(boarded2)
    (boarded2 / "script.md").write_text((boarded2 / "script.md").read_text() + "\nOne more line.\n")
    board = next(s for s in stages(p) if s.id == "board")
    assert (board.state, board.command) == ("ready", "acs story board")
    assert board.detail == "The script changed — re-storyboarding keeps unchanged pictures and voice lines"
    stage = boarded2 / ".reboard-T"
    stage.mkdir()
    (stage / "journal.json").write_text('{"steps": [], "done": 0}')
    board = next(s for s in stages(p) if s.id == "board")
    assert board.detail == "an interrupted re-storyboard — run Storyboard to finish it"
    assert "acs story board --force" not in STORY_COMMANDS


def test_sound_stage_offers_planning_new_beats(voiced):
    from storykit.project import StoryProject
    from storykit.sound.plan import SoundPlan, save_plan
    from storykit.stages import stages
    p = StoryProject.load(voiced)
    first = p.storyboard().beats[0].id
    save_plan(p, SoundPlan(planned=[first]))
    sound = next(s for s in stages(p) if s.id == "sound")
    n = len(p.storyboard().beats) - 1
    assert (sound.state, sound.command) == ("ready", "acs story sound")
    assert sound.detail == f"plan sound for {n} new beat{'s' if n != 1 else ''}"


def test_music_stage_offers_planning_new_chapters(voiced):
    from storykit.music.plan import MusicCue, MusicPlan, save_plan
    from storykit.project import StoryProject
    from storykit.stages import stages
    p = StoryProject.load(voiced)
    save_plan(p, MusicPlan(cues=[MusicCue(id="c01", chapter="One", tags="t", bpm=80, key="D minor")]))
    music = next(s for s in stages(p) if s.id == "music")
    assert (music.state, music.detail, music.command) == ("ready", "plan music for 1 new chapter", "acs story music")


def test_publish_stage_states(voiced):
    from storykit.stages import STORY_COMMANDS, stages
    from typer.testing import CliRunner
    from storykit.cli import app
    from storykit.project import StoryProject
    from storykit.publish.model import load_publish, save_publish
    r = CliRunner()
    for args in (["images"], ["render"]):
        assert r.invoke(app, [*args, "-p", str(voiced)]).exit_code == 0
    stage = lambda: next(s for s in stages(StoryProject.load(voiced)) if s.id == "publish")
    assert "acs story publish" in STORY_COMMANDS
    assert (stage().state, stage().detail, stage().command) == ("ready", "no publish kit yet", "acs story publish")
    assert r.invoke(app, ["publish", "-p", str(voiced)]).exit_code == 0
    assert (stage().state, stage().detail) == ("done", "kit ready")
    p = StoryProject.load(voiced)
    plan = load_publish(p)
    plan.thumbnails[0].status, plan.thumbnails[0].reason = "needs_you", "soft"
    save_publish(p, plan)
    s = stage()
    assert (s.state, s.detail, s.command) == ("ready", "the kit is out of date", "acs story publish")
    # a rebuild keeps the unchanged image's verdict, so the stage waits for you
    assert r.invoke(app, ["publish", "-p", str(voiced)]).exit_code == 0
    assert (stage().state, stage().detail, stage().command) == ("needs_you", "approve or redo: thumbnail 1 — soft",
                                                                None)
    assert r.invoke(app, ["publish", "--accept", "1", "-p", str(voiced)]).exit_code == 0
    assert stage().state == "done"
    plan = load_publish(StoryProject.load(voiced))
    plan.drafted_from = "older"
    save_publish(StoryProject.load(voiced), plan)
    assert r.invoke(app, ["publish", "-p", str(voiced)]).exit_code == 0
    assert stage().detail.endswith("the script changed since this was drafted — redraft?")
    assert stage().detail == "kit ready · the script changed since this was drafted — redraft?"


def test_publish_stage_names_a_thumbnail_whose_beat_is_gone(voiced):
    from storykit.publish.model import load_publish, save_publish
    for args in (["images"], ["render"], ["publish"]):
        run(*args, "-p", str(voiced))
    stage = lambda: by_id(load(voiced))["publish"]
    assert stage().state == "done"
    p = load(voiced)
    card = next(b.id for b in p.storyboard().beats if b.kind == "card")
    plan = load_publish(p)
    plan.thumbnails[0].beat, plan.thumbnails[1].beat = "b999", card     # as after a re-storyboard
    save_publish(p, plan)
    s = stage()
    assert (s.state, s.command) == ("needs_you", None)
    assert s.detail == (f"thumbnail 1: beat b999 no longer exists — pick another picture; "
                        f"thumbnail 2: {card} has no chosen picture")
    shutil.rmtree(voiced / "export" / "publish")                         # no kit yet: still needs you, not "ready"
    assert stage().state == "needs_you"
