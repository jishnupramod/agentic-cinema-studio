import os
import shutil
from pathlib import Path

import yaml
from PIL import Image
from typer.testing import CliRunner

from .conftest import approve_videos
from filmkit import sheets as sh
from filmkit.audio.takes import DialogueTake, write_dialogue_take
from filmkit.audio.voices import AuditionRecord, VoiceSpec, reference_path, save_voice, voice_hash
from filmkit.cli import app
from filmkit.models import SheetPickRecord, SheetRecord, Status
from filmkit.project import Project
from filmkit.scaffold import init_project
from filmkit.sound.plan import set_watched
from filmkit.stages import FILM_COMMANDS, next_step, stages

runner = CliRunner()
LINE = "It will reach the sea."
SEEN: set[str] = set()      # every command any test saw a stage emit


def by_id(p):
    out = {s.id: s for s in stages(p)}
    SEEN.update(s.command for s in out.values() if s.command)
    n = next_step(p)
    if n.command:
        SEEN.add(n.command)
    return out


def set_status(root, shot_id, status):
    Project.load(root).update_shot(shot_id, lambda s: setattr(s, "status", status))


def set_all(root, status):
    for s in Project.load(root).shots:
        set_status(root, s.id, status)


def disable_sound(root):
    film = yaml.safe_load((root / "film.yaml").read_text())
    film["sound"] = {"enabled": False}
    (root / "film.yaml").write_text(yaml.safe_dump(film))


def add_dialogue(root, shot_id="s01_sh01", text=f"MIRA: {LINE}"):
    shots = yaml.safe_load((root / "shots.yaml").read_text())
    for s in shots:
        if s["id"] == shot_id:
            s["dialogue"] = text
    (root / "shots.yaml").write_text(yaml.safe_dump(shots, sort_keys=False))


# --- breakdown ---------------------------------------------------------------

def test_fresh_init_needs_breakdown(tmp_path):
    root = tmp_path / "film"
    init_project(root, blank=True)
    (root / "script.md").write_text("# Film\n\nINT. LIGHTHOUSE - DAY\nMira looks out.\n")
    p = Project.load(root)
    assert by_id(p)["breakdown"].state == "ready"
    n = next_step(p)
    assert (n.stage, n.command, n.needs_you) == ("breakdown", "acs film breakdown", False)


def test_placeholder_script_blocks_breakdown(tmp_path):
    root = tmp_path / "film"
    init_project(root, blank=True)
    p = Project.load(root)
    st = by_id(p)["breakdown"]
    assert st.state == "blocked" and "placeholder" in st.detail
    r = runner.invoke(app, ["status", "-p", str(root)])
    assert r.exit_code == 0 and "blocked: " in r.output and "placeholder" in r.output


def test_missing_script_blocks_breakdown(tmp_path):
    root = tmp_path / "film"
    init_project(root, blank=True)
    (root / "script.md").unlink()
    st = by_id(Project.load(root))["breakdown"]
    assert st.state == "blocked" and "script.md" in st.detail and st.command is None
    n = next_step(Project.load(root))
    assert (n.stage, n.command, n.needs_you) == ("breakdown", None, False)


# --- sheets ------------------------------------------------------------------

def _candidate(p, subject):
    rec = SheetRecord(take_id="s001", subject=subject.kind, subject_id=subject.id, outcome="ok", file="s001.png",
                      prompt="x", seed=1, template="t", width=8, height=8, created="2026-01-01T00:00:00+00:00")
    sh.write_record(p, subject, rec)
    sh.write_pick(p, subject, SheetPickRecord(status="recommended", take_id="s001", created="2026-01-01T00:00:00+00:00"))


def test_sheets_ready_then_needs_you_then_done(make_project):
    root = make_project()
    for rel in ("characters/mira", "characters/tom", "locations/lighthouse"):
        shutil.rmtree(root / "bible" / rel / "refs")
    p = Project.load(root)
    st = by_id(p)["sheets"]
    assert (st.state, st.command) == ("ready", "acs film sheets draw")
    assert next_step(p).command == "acs film sheets draw"
    for s in sh.all_subjects(p):
        _candidate(p, s)
    st = by_id(p)["sheets"]
    assert (st.state, st.command) == ("needs_you", None)
    n = next_step(p)
    assert (n.stage, n.command, n.needs_you) == ("sheets", None, True) and "approve sheets" in n.why
    for s in sh.all_subjects(p):
        refs = sh.bible_dir(p, s) / "refs"
        refs.mkdir()
        Image.new("RGB", (8, 8)).save(refs / "00_sheet.png")
    assert by_id(p)["sheets"].state == "done"
    assert by_id(p)["keyframes"].state == "ready"


# --- voices and dialogue -----------------------------------------------------

def _audition(root):
    d = root / "bible/characters/mira/voice/auditions"
    d.mkdir(parents=True)
    (d / "a001.wav").write_bytes(b"x")
    rec = AuditionRecord(audition_id="a001", text="hi", instruct="", seed=1, engine="e", file="a001.wav",
                         duration=1.0, created="2026-01-01T00:00:00+00:00")
    (d / "a001.json").write_text(rec.model_dump_json())


def test_voices_draft_audition_approve(make_project):
    root = make_project()
    add_dialogue(root)
    p = Project.load(root)
    st = by_id(p)["voices"]
    assert (st.state, st.command) == ("ready", "acs film voices draft")
    assert by_id(p)["dialogue"].state == "blocked"
    assert next_step(p).command == "acs film voices draft"
    save_voice(root, "mira", VoiceSpec(description="a girl"))
    st = by_id(p)["voices"]
    assert (st.state, st.command) == ("ready", "acs film voices audition")
    _audition(root)
    st = by_id(p)["voices"]
    assert (st.state, st.command) == ("needs_you", None)
    assert next_step(p).needs_you is True
    save_voice(root, "mira", VoiceSpec(description="a girl", approved="a001"))
    assert by_id(p)["voices"].state == "done"


def test_dialogue_ready_needs_you_done(make_project):
    root = make_project()
    add_dialogue(root)
    save_voice(root, "mira", VoiceSpec(instruct="female", seed=7, ref_text="Hello.", approved="a001"))
    ref = reference_path(root, "mira")
    ref.write_bytes(b"reference-audio")
    p = Project.load(root)
    st = by_id(p)["dialogue"]
    assert (st.state, st.command) == ("ready", "acs film dialogue")
    assert not (root / "takes/s01_sh01/dialogue").exists()
    write_dialogue_take(root, DialogueTake(take_id="d001", shot_id="s01_sh01", outcome="ok", speaker="mira",
                                           text=LINE, engine="omnivoice", voice_hash=voice_hash(root, "mira"),
                                           file="d001.wav", duration=2.0, verdict="pass"))
    st = by_id(p)["dialogue"]
    assert (st.state, st.command) == ("needs_you", None) and "1 recommended" in st.detail
    p.update_shot("s01_sh01", lambda s: setattr(s.approved, "dialogue", "d001"))
    assert by_id(p)["dialogue"].state == "done"


def test_edited_line_makes_old_takes_stale(make_project):
    root = make_project()
    add_dialogue(root)
    save_voice(root, "mira", VoiceSpec(instruct="female", seed=7, ref_text="Hello.", approved="a001"))
    reference_path(root, "mira").write_bytes(b"reference-audio")
    write_dialogue_take(root, DialogueTake(take_id="d001", shot_id="s01_sh01", outcome="ok", speaker="mira",
                                           text=LINE, engine="omnivoice", voice_hash=voice_hash(root, "mira"),
                                           file="d001.wav", duration=2.0, verdict="fail", wer=0.5))
    p = Project.load(root)
    assert by_id(p)["dialogue"].state == "needs_you"        # checked, not passing: yours to judge
    add_dialogue(root, text="MIRA: A different line now.")
    st = by_id(Project.load(root))["dialogue"]
    assert (st.state, st.command) == ("ready", "acs film dialogue")
    add_dialogue(root)
    write_dialogue_take(root, DialogueTake(take_id="d001", shot_id="s01_sh01", outcome="ok", speaker="mira",
                                           text=LINE, engine="omnivoice", voice_hash=voice_hash(root, "mira"),
                                           file="d001.wav", duration=2.0))     # unchecked
    assert by_id(Project.load(root))["dialogue"].state == "ready"



def test_stale_dialogue_reopens_dialogue_stage(make_project):
    root = make_project()
    add_dialogue(root)
    save_voice(root, "mira", VoiceSpec(instruct="female", seed=7, ref_text="Hello.", approved="a001"))
    reference_path(root, "mira").write_bytes(b"reference-audio")
    write_dialogue_take(root, DialogueTake(take_id="d001", shot_id="s01_sh01", outcome="ok", speaker="mira",
                                           text=LINE, engine="omnivoice", voice_hash=voice_hash(root, "mira"),
                                           file="d001.wav", duration=2.0, verdict="pass"))
    Project.load(root).update_shot("s01_sh01", lambda s: setattr(s.approved, "dialogue", "d001"))
    assert by_id(Project.load(root))["dialogue"].state == "done"

    add_dialogue(root, text="MIRA: A different line now.")
    st = by_id(Project.load(root))["dialogue"]
    assert (st.state, st.command) == ("ready", "acs film dialogue")
    assert st.detail.startswith("0 of 1 lines approved") and st.detail.endswith(" · 1 stale")
    write_dialogue_take(root, DialogueTake(take_id="d002", shot_id="s01_sh01", outcome="ok", speaker="mira",
                                           text="A different line now.", engine="omnivoice",
                                           voice_hash=voice_hash(root, "mira"), file="d002.wav", duration=2.0,
                                           verdict="pass"))
    st = by_id(Project.load(root))["dialogue"]
    assert st.state == "needs_you" and "1 recommended" in st.detail and st.detail.endswith(" · 1 stale")
    Project.load(root).update_shot("s01_sh01", lambda s: setattr(s.approved, "dialogue", "d002"))
    assert by_id(Project.load(root))["dialogue"].state == "done"

def test_no_dialogue_and_no_sound_turn_stages_off(make_project):
    root = make_project()
    disable_sound(root)
    p = Project.load(root)
    got = by_id(p)
    assert [got[i].state for i in ("voices", "dialogue", "sound")] == ["off", "off", "off"]
    assert got["sheets"].state == "done"
    n = next_step(p)
    assert (n.stage, n.command) == ("keyframes", "acs film direct keyframes")


# --- keyframes and videos ----------------------------------------------------

def test_keyframes_and_videos_states(make_project):
    root = make_project()
    disable_sound(root)
    p = Project.load(root)
    got = by_id(p)
    assert (got["keyframes"].state, got["keyframes"].command) == ("ready", "acs film direct keyframes")
    assert got["videos"].state == "blocked"
    set_all(root, Status.keyframe_ready)
    p = Project.load(root)
    got = by_id(p)
    assert (got["keyframes"].state, got["keyframes"].command) == ("needs_you", None)
    assert not (root / "takes").exists()      # guarded: no listing created a take folder
    n = next_step(p)
    assert (n.stage, n.command, n.needs_you) == ("keyframes", None, True)
    set_all(root, Status.keyframe_approved)
    p = Project.load(root)
    got = by_id(p)
    assert got["keyframes"].state == "done"
    assert (got["videos"].state, got["videos"].command) == ("ready", "acs film direct videos")
    set_all(root, Status.video_ready)
    assert by_id(Project.load(root))["videos"].state == "needs_you"
    set_all(root, Status.approved)
    p = Project.load(root)
    assert by_id(p)["videos"].state == "done"
    assert next_step(p).command == "acs film preview"



def _edit_shot(root, shot_id, **fields):
    shots = yaml.safe_load((root / "shots.yaml").read_text())
    for s in shots:
        if s["id"] == shot_id:
            s.update(fields)
    (root / "shots.yaml").write_text(yaml.safe_dump(shots, sort_keys=False))


def test_stale_keyframe_makes_stage_ready_then_needs_you(make_project):
    from filmkit.backends.fake import FakeBackend
    from filmkit.brain.fake import FakeBrain
    from filmkit.director import direct_keyframes
    from filmkit.state import approve
    root = make_project()
    approve_videos(root)
    disable_sound(root)
    assert by_id(Project.load(root))["keyframes"].state == "done"
    _edit_shot(root, "s01_sh01", action="Mira waves from the window")
    before = tree(root)
    p = Project.load(root)
    st = by_id(p)["keyframes"]
    assert (st.state, st.command) == ("ready", "acs film direct keyframes")
    assert st.detail.endswith(" · 1 stale")
    assert by_id(p)["videos"].state == "blocked"
    assert tree(root) == before

    direct_keyframes(p, FakeBackend(), FakeBrain(), seed=1, log=lambda *a: None)
    p = Project.load(root)
    st = by_id(p)["keyframes"]
    assert (st.state, st.command) == ("needs_you", None)
    assert "1 recommended" in st.detail and st.detail.endswith(" · 1 stale")

    approve(p, "s01_sh01", "k002")
    got = by_id(Project.load(root))
    assert got["keyframes"].state == "done" and "1 stale" not in got["keyframes"].detail
    assert (got["videos"].state, got["videos"].command) == ("ready", "acs film direct videos")


def test_stale_video_makes_videos_stage_ready_then_needs_you(make_project):
    from filmkit.backends.fake import FakeBackend
    from filmkit.brain.fake import FakeBrain
    from filmkit.director import direct_videos
    root = make_project()
    approve_videos(root)
    disable_sound(root)
    _edit_shot(root, "s01_sh02", duration=2)
    p = Project.load(root)
    got = by_id(p)
    assert got["keyframes"].state == "done"
    assert (got["videos"].state, got["videos"].command) == ("ready", "acs film direct videos")
    assert got["videos"].detail.endswith(" · 1 stale")
    direct_videos(p, FakeBackend(), FakeBrain(), seed=1, log=lambda *a: None)
    st = by_id(Project.load(root))["videos"]
    assert st.state == "needs_you" and st.detail.endswith(" · 1 stale")


WAITING = " · 1 waiting for the previous shot's video"


def test_stale_chained_shot_waits_on_videos(make_project):
    """s02_sh01 is chained after s01_sh02. Re-approving s01_sh02's keyframe clears its video, so the chained
    keyframe is stale with nothing to chain from: it is not Keyframes work, and Videos runs for s01_sh02."""
    from filmkit.backends.fake import FakeBackend
    from filmkit.brain.fake import FakeBrain
    from filmkit.director import direct_keyframes
    from filmkit.state import approve
    root = make_project()
    approve_videos(root)
    disable_sound(root)
    _edit_shot(root, "s01_sh02", action="Tom enters and bows")
    p = Project.load(root)
    direct_keyframes(p, FakeBackend(), FakeBrain(), seed=1, log=lambda *a: None)
    approve(Project.load(root), "s01_sh02", "k002")
    p = Project.load(root)
    assert p.shot("s01_sh02").approved.video is None
    before = tree(root)
    got = by_id(p)
    assert got["keyframes"].state == "done", got["keyframes"]
    assert got["keyframes"].detail == "2 of 3 shots have an approved keyframe" + WAITING
    assert (got["videos"].state, got["videos"].command) == ("ready", "acs film direct videos")
    assert got["videos"].detail == "1 of 3 shots approved · 1 to animate", got["videos"]
    assert (next_step(p).stage, next_step(p).command) == ("videos", "acs film direct videos")
    assert tree(root) == before


def test_planned_chained_shot_waits_on_videos(make_project):
    """A planned chained shot whose previous shot has no approved video waits on Videos too."""
    from filmkit.backends.fake import FakeBackend
    from filmkit.brain.fake import FakeBrain
    from filmkit.director import direct_keyframes
    from filmkit.state import approve
    root = make_project()
    disable_sound(root)
    set_status(root, "s01_sh01", Status.approved)
    p = Project.load(root)
    st = by_id(p)["keyframes"]
    assert (st.state, st.command) == ("ready", "acs film direct keyframes")
    assert st.detail == "1 shot planned" + WAITING, st
    direct_keyframes(p, FakeBackend(), FakeBrain(), shot_ids=["s01_sh02"], seed=1, log=lambda *a: None)
    st = by_id(Project.load(root))["keyframes"]
    assert st.state == "needs_you" and st.detail.endswith(WAITING), st
    approve(Project.load(root), "s01_sh02", "k001")
    got = by_id(Project.load(root))
    assert got["keyframes"].state == "done" and got["keyframes"].detail.endswith(WAITING), got["keyframes"]
    assert (got["videos"].state, got["videos"].command) == ("ready", "acs film direct videos")


def test_chained_shot_with_keyframe_approved_waits_and_is_not_animated(make_project):
    """A chained shot whose approved keyframe went stale (its previous shot's video was cleared) is neither
    animated by `direct videos` nor counted by Videos."""
    from filmkit.backends.fake import FakeBackend
    from filmkit.brain.fake import FakeBrain
    from filmkit.director import direct_keyframes, direct_videos
    from filmkit.state import approve
    root = make_project()
    approve_videos(root)
    disable_sound(root)
    p = Project.load(root)
    k = p.shot("s02_sh01").approved.keyframe
    # s02_sh01 has its keyframe approved but no video yet
    p.update_shot("s02_sh01", lambda s: (setattr(s.approved, "video", None),
                                         setattr(s, "status", Status.keyframe_approved)))
    _edit_shot(root, "s01_sh02", action="Tom enters and bows")
    direct_keyframes(Project.load(root), FakeBackend(), FakeBrain(), seed=1, log=lambda *a: None)
    approve(Project.load(root), "s01_sh02", "k002")
    p = Project.load(root)
    assert p.shot("s02_sh01").approved.keyframe == k
    got = by_id(p)
    assert got["keyframes"].state == "done" and got["keyframes"].detail.endswith(WAITING), got["keyframes"]
    assert got["videos"].detail == "1 of 3 shots approved · 1 to animate", got["videos"]
    result = direct_videos(p, FakeBackend(), FakeBrain(), seed=1, log=lambda *a: None)
    assert [o.shot_id for o in result.outcomes] == ["s01_sh02"]


def test_edited_take_awaiting_approval_is_work_again(make_project):
    """A shot whose only keyframe takes went stale before any was approved is work (`ready`), not waiting for
    you with nothing to approve."""
    from filmkit.backends.fake import FakeBackend
    from filmkit.brain.fake import FakeBrain
    from filmkit.director import direct_keyframes
    root = make_project()
    approve_videos(root, ["s01_sh01"])
    disable_sound(root)
    direct_keyframes(Project.load(root), FakeBackend(), FakeBrain(), seed=1, log=lambda *a: None)
    assert by_id(Project.load(root))["keyframes"].state == "needs_you"
    _edit_shot(root, "s01_sh02", action="Tom enters and bows")
    st = by_id(Project.load(root))["keyframes"]
    assert (st.state, st.command) == ("ready", "acs film direct keyframes"), st


def _drive(root, limit=20):
    """Follow next_step with the fake director, approving every recommended take when it needs you, until the
    next step is Preview. Returns the (stage, command) steps taken. Fails if a step comes straight back
    unchanged (as the studio chain stops as stuck)."""
    from filmkit.backends.fake import FakeBackend
    from filmkit.brain.fake import FakeBrain
    from filmkit.director import direct_keyframes, direct_videos, recommended_approval
    from filmkit.state import approve
    steps, last = [], None
    for _ in range(limit):
        p = Project.load(root)
        n = next_step(p)
        if n.stage == "preview":
            return steps
        key = (n.stage, n.command, n.why)
        assert key != last, f"stuck at {key}; steps={steps}"
        last = key
        steps.append((n.stage, n.command))
        if n.needs_you:
            for shot in p.shots:
                pick = recommended_approval(p, shot)
                if pick is not None:
                    approve(p, shot.id, pick[1])
        elif n.command == "acs film direct keyframes":
            direct_keyframes(p, FakeBackend(), FakeBrain(), seed=1, log=lambda *a: None)
        elif n.command == "acs film direct videos":
            direct_videos(p, FakeBackend(), FakeBrain(), seed=1, log=lambda *a: None)
        else:
            raise AssertionError(f"unexpected step {n}; steps={steps}")
    raise AssertionError(f"no end after {limit} steps: {steps}")


def test_edit_before_a_chained_shot_runs_to_done(make_project):
    root = make_project()
    approve_videos(root)
    disable_sound(root)
    before = {s.id: s.approved.video for s in Project.load(root).shots}
    _edit_shot(root, "s01_sh02", action="Tom enters and bows")
    steps = _drive(root)
    assert steps[0] == ("keyframes", "acs film direct keyframes")
    p = Project.load(root)
    got = by_id(p)
    assert got["keyframes"].state == got["videos"].state == "done", (got["keyframes"], got["videos"])
    assert "waiting" not in got["keyframes"].detail
    after = {s.id: s.approved.video for s in p.shots}
    assert after["s01_sh01"] == before["s01_sh01"]
    assert after["s01_sh02"] != before["s01_sh02"] and after["s02_sh01"] != before["s02_sh01"], (before, after)
    assert p.shot("s02_sh01").approved.keyframe != "k001"


def test_fresh_film_with_a_chained_shot_runs_to_done(make_project):
    root = make_project()
    disable_sound(root)
    _drive(root)
    p = Project.load(root)
    assert all(s.approved.video for s in p.shots)

def test_sound_follows_videos(make_project):
    root = make_project()
    approve_videos(root)
    p = Project.load(root)
    st = by_id(p)["sound"]
    assert (st.state, st.command) == ("ready", "acs film sound plan")
    assert next_step(p).command == "acs film sound plan"
    (root / "sound.yaml").write_text("effects: [{id: e01}]")
    st = by_id(p)["sound"]
    assert (st.state, st.command) == ("blocked", None)
    n = next_step(p)
    assert (n.stage, n.command, n.needs_you) == ("sound", None, False)
    (root / "sound.yaml").write_text(yaml.safe_dump({"effects": [
        {"id": "e01", "shot": "s01_sh02", "video": "v001", "at": 0.2, "seconds": 2, "prompt": "door"}]}))
    assert by_id(p)["sound"].command == "acs film sound plan"      # shots not yet watched
    set_watched(p, {s.id: s.approved.video for s in p.shots})
    assert by_id(p)["sound"].command == "acs film sound make"


# --- preview and export ------------------------------------------------------

def _stamp(path, t):
    os.utime(path, (t, t))


def test_preview_and_export_freshness(make_project):
    root = make_project()
    approve_videos(root)
    disable_sound(root)
    p = Project.load(root)
    got = by_id(p)
    assert (got["preview"].state, got["preview"].command) == ("ready", "acs film preview")
    assert (got["export"].state, got["export"].command) == ("ready", "acs film export")
    sidecars = [root / "takes/s01_sh01/video/v001.json", root / "takes/s01_sh01/keyframe/k001.json"]
    assert all(s.is_file() for s in sidecars)
    for s in sidecars:
        _stamp(s, 1_000_000)
    for s in (root / "takes").rglob("*.json"):
        _stamp(s, 1_000_000)
    _stamp(root / "shots.yaml", 1_000_000)
    (root / "export").mkdir()
    for name in ("preview.mp4", "timeline.fcpxml"):
        (root / "export" / name).write_text("x")
        _stamp(root / "export" / name, 2_000_000)
    got = by_id(p)
    assert got["preview"].state == "done" and got["export"].state == "done"
    assert next_step(p).stage is None and next_step(p).why == "all done"
    _stamp(sidecars[0], 3_000_000)
    got = by_id(p)
    assert got["preview"].state == "ready" and got["export"].state == "ready"
    _stamp(sidecars[0], 1_000_000)
    _stamp(root / "shots.yaml", 1_000_000)
    assert by_id(p)["preview"].state == "done"
    # re-approving an older take rewrites shots.yaml but leaves that take's sidecar old
    p.update_shot("s01_sh01", lambda s: setattr(s.approved, "video", "v001"))
    assert (root / "shots.yaml").stat().st_mtime > 2_000_000
    assert by_id(Project.load(root))["preview"].state == "ready"
    _stamp(root / "shots.yaml", 1_000_000)
    (root / "sound").mkdir()
    (root / "sound/picks.yaml").write_text("e01: t001\n")
    _stamp(root / "sound/picks.yaml", 3_000_000)
    assert by_id(p)["preview"].state == "ready"


def test_preview_blocked_until_videos_done(make_project):
    got = by_id(Project.load(make_project()))
    assert got["preview"].state == "blocked" and got["export"].state == "blocked"


# --- invariants --------------------------------------------------------------

def tree(root: Path):
    return {str(p.relative_to(root)): p.stat().st_mtime_ns for p in sorted(root.rglob("*"))}


def test_stages_never_write(make_project):
    root = make_project()
    add_dialogue(root)
    add_dialogue(root, "s01_sh02", "TOM: hello")
    save_voice(root, "mira", VoiceSpec(instruct="female", seed=7, ref_text="Hello.", approved="a001"))
    reference_path(root, "mira").write_bytes(b"ref")
    set_status(root, "s01_sh01", Status.keyframe_ready)
    set_status(root, "s01_sh02", Status.video_ready)
    set_status(root, "s02_sh01", Status.keyframe_approved)
    before = tree(root)
    for _ in range(2):
        p = Project.load(root)
        stages(p)
        next_step(p)
    assert tree(root) == before
    approve_videos(root)
    disable_sound(root)
    before = tree(root)
    p = Project.load(root)
    stages(p)
    next_step(p)
    assert tree(root) == before


def test_every_emitted_command_is_listed():
    assert SEEN, "run after the stage tests"
    assert SEEN <= set(FILM_COMMANDS)


# --- the status command ------------------------------------------------------

def test_status_prints_next_step(make_project):
    root = make_project()
    r = runner.invoke(app, ["status", "-p", str(root)])
    assert r.exit_code == 0 and r.output.strip().splitlines()[-1] == "next: acs film direct keyframes"
    set_all(root, Status.keyframe_ready)
    r = runner.invoke(app, ["status", "-p", str(root)])
    last = r.output.strip().splitlines()[-1]
    assert last.startswith("needs you: ")
