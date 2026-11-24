import json
from pathlib import Path

import yaml
from PIL import Image

from filmkit.audio.takes import DialogueTake, write_dialogue_take
from filmkit.audio.voices import VoiceSpec, reference_path, save_voice, voice_hash
from filmkit.backends.fake import FakeBackend
from filmkit.freshness import (
    Freshness,
    ShotFreshness,
    digest,
    file_sha,
    shot_freshness,
    stale_set,
    stale_warnings,
    take_staleness,
)
from filmkit.models import TakeOverrides
from filmkit.pipeline import VideoTemplates, generate_video_take, run_keyframes
from filmkit.project import Project
from filmkit.state import approve

from .conftest import approve_videos

quiet = lambda *a, **k: None

FRESH = Freshness("fresh")
NONE = Freshness("none")
LINE = "It will reach the sea."


# --- helpers -------------------------------------------------------------------------

def _edit_shot(root, shot_id, **fields):
    shots = yaml.safe_load((root / "shots.yaml").read_text())
    for s in shots:
        if s["id"] == shot_id:
            s.update(fields)
    (root / "shots.yaml").write_text(yaml.safe_dump(shots, sort_keys=False))


def _edit_yaml(path, **fields):
    data = yaml.safe_load(path.read_text())
    data.update(fields)
    path.write_text(yaml.safe_dump(data, sort_keys=False))


def _strip_basis(root, shot_id, kind, take_id):
    path = root / "takes" / shot_id / kind / f"{take_id}.json"
    data = json.loads(path.read_text())
    data.pop("basis", None)
    path.write_text(json.dumps(data))


def _fresh(project, shot_id):
    return shot_freshness(project, project.shot(shot_id))


def _new_video(p, shot_id, overrides=None):
    templates = VideoTemplates.prepare(p, FakeBackend(), need_plain=True, need_end_frame=False)
    return generate_video_take(p, FakeBackend(), shot_id, templates=templates, seed=5,
                               overrides=overrides, log=quiet)


def snapshot(root):
    """Every path under root with its mtime: equal snapshots mean nothing was created, removed or changed."""
    return {str(p.relative_to(root)): p.stat().st_mtime_ns for p in sorted(root.rglob("*"))}


# --- digests -------------------------------------------------------------------------

def test_digest_is_a_12_char_prefix_of_compact_json_sha256():
    import hashlib
    value = ["Mira looks", "wide shot", ["é"]]
    raw = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()
    assert digest(value) == hashlib.sha256(raw).hexdigest()[:12]


def test_file_sha_hashes_bytes_and_is_none_when_missing(tmp_path):
    import hashlib
    f = tmp_path / "a.bin"
    f.write_bytes(b"abc")
    assert file_sha(f) == hashlib.sha256(b"abc").hexdigest()
    f.write_bytes(b"abcd")
    assert file_sha(f) == hashlib.sha256(b"abcd").hexdigest()
    assert file_sha(tmp_path / "missing.bin") is None


# --- basis ---------------------------------------------------------------------------

def test_new_takes_record_basis(make_project):
    p = approve_videos(make_project())
    kf = p.read_take("s01_sh01", "k001")
    assert set(kf.basis) == {"text", "look", "refs"}
    assert all(len(v) == 12 for v in kf.basis.values())
    assert kf.basis["text"] == digest(["Mira looks out of the window", "wide shot"])
    chained = p.read_take("s02_sh01", "k001")
    assert chained.source == "chained" and chained.basis == {"source": "s01_sh02/v001"}
    video = p.read_take("s01_sh02", "v001")
    assert set(video.basis) == {"text", "duration", "keyframe"}
    assert video.basis["duration"] == "1" and video.basis["keyframe"] == "k001"


def test_failed_takes_record_basis_too(make_project):
    p = Project.load(make_project())
    run_keyframes(p, FakeBackend(fail_stems={"s01_sh01/k001"}), shot_ids=["s01_sh01"], log=quiet)
    rec = p.read_take("s01_sh01", "k001")
    assert rec.outcome == "failed" and set(rec.basis) == {"text", "look", "refs"}


def test_fresh_after_generation(make_project):
    p = approve_videos(make_project())
    for shot in p.shots:
        assert shot_freshness(p, shot) == ShotFreshness(keyframe=FRESH, video=FRESH, dialogue=NONE)
        assert shot_freshness(p, shot).stale() == {}
    assert stale_set(p) == {}
    assert stale_warnings(p) == []


def test_no_approvals_is_none(make_project):
    p = Project.load(make_project())
    assert _fresh(p, "s01_sh01") == ShotFreshness(keyframe=NONE, video=NONE, dialogue=NONE)


# --- keyframe ------------------------------------------------------------------------

def test_action_edit_stales_keyframe_and_video(make_project):
    root = make_project()
    approve_videos(root)
    _edit_shot(root, "s01_sh01", action="Mira closes the window")
    p = Project.load(root)
    f = _fresh(p, "s01_sh01")
    assert f.keyframe == Freshness("stale", "action or camera changed")
    assert f.video == Freshness("stale", "its keyframe is stale")
    assert f.stale() == {"keyframe": "action or camera changed", "video": "its keyframe is stale"}
    # the video take on its own also sees the edit
    shot = p.shot("s01_sh01")
    assert take_staleness(p, shot, p.read_take("s01_sh01", "v001")) == "action, camera or style reminder changed"
    assert stale_set(p) == {"s01_sh01: keyframe": "action or camera changed",
                            "s01_sh01: video": "its keyframe is stale"}
    assert stale_warnings(p) == ["s01_sh01: keyframe is stale (action or camera changed)",
                                 "s01_sh01: video is stale (its keyframe is stale)"]


def test_camera_edit_stales_keyframe(make_project):
    root = make_project()
    approve_videos(root)
    _edit_shot(root, "s01_sh02", camera="close up")
    assert _fresh(Project.load(root), "s01_sh02").keyframe == Freshness("stale", "action or camera changed")


def test_reverting_an_edit_makes_the_take_fresh_again(make_project):
    root = make_project()
    approve_videos(root)
    _edit_shot(root, "s01_sh01", action="Mira closes the window")
    assert stale_set(Project.load(root))
    _edit_shot(root, "s01_sh01", action="Mira looks out of the window")
    p = Project.load(root)
    assert _fresh(p, "s01_sh01") == ShotFreshness(keyframe=FRESH, video=FRESH, dialogue=NONE)
    assert stale_set(p) == {}


def test_tokens_and_style_negative_stale_keyframe_look(make_project):
    root = make_project()
    approve_videos(root)
    look = "style, characters, location or their tokens changed"
    mira = root / "bible/characters/mira/character.yaml"
    original = mira.read_text()
    _edit_yaml(mira, tokens="Mira, girl with blue scarf")
    p = Project.load(root)
    assert _fresh(p, "s01_sh01").keyframe == Freshness("stale", look)
    assert _fresh(p, "s01_sh01").video == Freshness("stale", "its keyframe is stale")
    assert _fresh(p, "s01_sh02").keyframe == Freshness("stale", look)
    mira.write_text(original)

    _edit_yaml(root / "bible/style/style.yaml", negative="photo, blurry, text")
    p = Project.load(root)
    assert _fresh(p, "s01_sh01").keyframe == Freshness("stale", look)
    assert _fresh(p, "s02_sh01").keyframe == FRESH          # chained keyframes have no look
    _edit_yaml(root / "bible/style/style.yaml", negative="photo, blurry")

    _edit_yaml(root / "bible/locations/lighthouse/location.yaml", tokens="on a cliff")
    p = Project.load(root)
    assert _fresh(p, "s01_sh01").keyframe == Freshness("stale", look)
    assert _fresh(p, "s01_sh02").keyframe == FRESH          # no location on this shot

    _edit_yaml(root / "bible/locations/lighthouse/location.yaml", tokens="inside a stone lighthouse")
    _edit_shot(root, "s01_sh02", characters=["mira"])
    assert _fresh(Project.load(root), "s01_sh02").keyframe == Freshness("stale", look)


def test_reference_bytes_change_stales_keyframe(make_project):
    root = make_project()
    approve_videos(root)
    ref = root / "bible/characters/mira/refs/a_sheet.png"
    assert "bible/characters/mira/refs/a_sheet.png" in Project.load(root).read_take("s01_sh01", "k001").refs
    Image.new("RGB", (64, 64), (0, 255, 0)).save(ref)
    p = Project.load(root)
    assert _fresh(p, "s01_sh01").keyframe == Freshness("stale", "a reference image changed")
    assert _fresh(p, "s01_sh02").keyframe == Freshness("stale", "a reference image changed")
    ref.unlink()                                            # a missing file counts as changed
    assert _fresh(Project.load(root), "s01_sh01").keyframe == Freshness("stale", "a reference image changed")


def test_text_is_checked_before_look_and_refs(make_project):
    root = make_project()
    approve_videos(root)
    _edit_shot(root, "s01_sh01", action="Mira closes the window")
    _edit_yaml(root / "bible/style/style.yaml", negative="text")
    (root / "bible/characters/mira/refs/a_sheet.png").unlink()
    assert _fresh(Project.load(root), "s01_sh01").keyframe.reason == "action or camera changed"


# --- video ---------------------------------------------------------------------------

def test_reminder_and_duration_stale_video(make_project):
    root = make_project()
    approve_videos(root)
    _edit_yaml(root / "bible/style/style.yaml", reminder="3D animation")
    p = Project.load(root)
    f = _fresh(p, "s01_sh01")
    assert f.keyframe == FRESH
    assert f.video == Freshness("stale", "action, camera or style reminder changed")
    _edit_yaml(root / "bible/style/style.yaml", reminder="2D animation")

    _edit_shot(root, "s01_sh01", duration=2)
    p = Project.load(root)
    assert _fresh(p, "s01_sh01") == ShotFreshness(keyframe=FRESH, video=Freshness("stale", "duration changed"),
                                                  dialogue=NONE)
    _edit_shot(root, "s01_sh01", duration=1)

    # the director's proposed duration on an unapproved take is not a change you made
    p = Project.load(root)
    proposal = _new_video(p, "s01_sh01", overrides=TakeOverrides(duration=2))
    assert proposal.outcome == "ok" and proposal.basis["duration"] == "2"
    assert take_staleness(p, p.shot("s01_sh01"), proposal) is None
    # approving it copies the duration onto the shot, so it stays fresh
    approve(p, "s01_sh01", proposal.take_id)
    p = Project.load(root)
    assert p.shot("s01_sh01").duration == 2
    assert _fresh(p, "s01_sh01").video == FRESH


def test_video_from_another_keyframe_is_stale(make_project):
    root = make_project()
    p = approve_videos(root, ["s01_sh01"])
    old = p.read_take("s01_sh01", "v001")
    run_keyframes(p, FakeBackend(), shot_ids=["s01_sh01"], log=quiet)
    approve(p, "s01_sh01", "k002")
    p = Project.load(root)
    assert take_staleness(p, p.shot("s01_sh01"), old) == "made from another keyframe"


# --- chained -------------------------------------------------------------------------

def test_chained_keyframe_stale_when_previous_video_changes(make_project):
    root = make_project()
    p = approve_videos(root)
    v2 = _new_video(p, "s01_sh02")
    approve(p, "s01_sh02", v2.take_id)
    p = Project.load(root)
    f = _fresh(p, "s02_sh01")
    assert f.keyframe == Freshness("stale", "the previous shot's video changed")
    assert f.video == Freshness("stale", "its keyframe is stale")
    assert _fresh(p, "s01_sh02") == ShotFreshness(keyframe=FRESH, video=FRESH, dialogue=NONE)


# --- takes from before this slice ----------------------------------------------------

def test_legacy_take_without_basis_uses_prompt(make_project):
    root = make_project()
    approve_videos(root)
    for shot_id, kind, take_id in [("s01_sh01", "keyframe", "k001"), ("s01_sh01", "video", "v001"),
                                   ("s02_sh01", "keyframe", "k001"), ("s02_sh01", "video", "v001")]:
        _strip_basis(root, shot_id, kind, take_id)
    p = Project.load(root)
    assert p.read_take("s01_sh01", "k001").basis is None
    assert stale_set(p) == {}

    _edit_shot(root, "s01_sh01", action="Mira closes the window")
    p = Project.load(root)
    shot = p.shot("s01_sh01")
    assert _fresh(p, "s01_sh01").keyframe == Freshness("stale", "prompt changed")
    assert _fresh(p, "s01_sh01").video == Freshness("stale", "its keyframe is stale")
    assert take_staleness(p, shot, p.read_take("s01_sh01", "v001")) == "prompt changed"
    _edit_shot(root, "s01_sh01", action="Mira looks out of the window")

    _edit_yaml(root / "bible/style/style.yaml", negative="text")
    assert _fresh(Project.load(root), "s01_sh01").keyframe == Freshness("stale", "prompt changed")
    _edit_yaml(root / "bible/style/style.yaml", negative="photo, blurry")

    _edit_yaml(root / "bible/style/style.yaml", reminder="3D")
    assert _fresh(Project.load(root), "s01_sh01").video == Freshness("stale", "prompt changed")
    _edit_yaml(root / "bible/style/style.yaml", reminder="2D animation")
    assert stale_set(Project.load(root)) == {}

    # a chained keyframe without a basis reads its source from refs[0]
    p = Project.load(root)
    v2 = _new_video(p, "s01_sh02")
    approve(p, "s01_sh02", v2.take_id)
    p = Project.load(root)
    assert _fresh(p, "s02_sh01").keyframe == Freshness("stale", "the previous shot's video changed")


def test_legacy_take_with_director_override_compares_the_override_prompt(make_project):
    root = make_project()
    p = approve_videos(root, ["s01_sh01"])
    path = root / "takes/s01_sh01/keyframe/k001.json"
    from filmkit.prompts import keyframe_prompt
    data = json.loads(path.read_text())
    data.pop("basis")
    data["overrides"] = {"prompt": "Mira at the window, dusk"}
    data["prompt"] = keyframe_prompt(p, p.shot("s01_sh01"), "Mira at the window, dusk")
    path.write_text(json.dumps(data))
    assert _fresh(Project.load(root), "s01_sh01").keyframe == FRESH


# --- dialogue ------------------------------------------------------------------------

def _set_film_engine(root, engine):
    film = yaml.safe_load((root / "film.yaml").read_text())
    film.setdefault("audio", {})["engine"] = engine
    (root / "film.yaml").write_text(yaml.safe_dump(film, sort_keys=False))


def _dialogue_project(make_project):
    root = make_project()
    _set_film_engine(root, "omnivoice")   # the takes below were made with it
    _edit_shot(root, "s01_sh01", dialogue=f"MIRA: {LINE}", approved={"dialogue": "d001"})
    save_voice(root, "mira", VoiceSpec(instruct="female, young", seed=7, ref_text="Hello.", approved="a001"))
    ref = reference_path(root, "mira")
    ref.parent.mkdir(parents=True, exist_ok=True)
    ref.write_bytes(b"reference-audio")
    write_dialogue_take(root, DialogueTake(take_id="d001", shot_id="s01_sh01", outcome="ok", speaker="mira",
                                           text=LINE, engine="omnivoice", voice_hash=voice_hash(root, "mira"),
                                           file="d001.wav", duration=2.0, verdict="pass"))
    return root


def test_dialogue_line_and_voice_changes(make_project):
    root = _dialogue_project(make_project)
    p = Project.load(root)
    assert _fresh(p, "s01_sh01") == ShotFreshness(keyframe=NONE, video=NONE, dialogue=FRESH)

    _edit_shot(root, "s01_sh01", dialogue="MIRA: It will never reach the sea.")
    p = Project.load(root)
    assert _fresh(p, "s01_sh01").dialogue == Freshness("stale", "line changed")
    assert stale_warnings(p) == ["s01_sh01: dialogue is stale (line changed)"]

    _edit_shot(root, "s01_sh01", dialogue=f"MIRA: (softly) {LINE}")   # delivery is not the text
    assert _fresh(Project.load(root), "s01_sh01").dialogue == FRESH

    reference_path(root, "mira").write_bytes(b"another voice")
    assert _fresh(Project.load(root), "s01_sh01").dialogue == Freshness("stale", "voice changed")


def test_dialogue_goes_stale_when_the_engine_changes(make_project):
    root = _dialogue_project(make_project)
    _set_film_engine(root, "voicestudio:omnivoice")   # a legacy "omnivoice" take is the same engine
    assert _fresh(Project.load(root), "s01_sh01").dialogue == FRESH
    _set_film_engine(root, "qwen3")
    assert _fresh(Project.load(root), "s01_sh01").dialogue == Freshness("stale", "made with another voice engine")
    # a voice that names its own engine wins over the film's
    save_voice(root, "mira", VoiceSpec(instruct="female, young", seed=7, ref_text="Hello.", approved="a001",
                                       engine="omnivoice"))
    assert _fresh(Project.load(root), "s01_sh01").dialogue == FRESH


def test_a_malformed_voice_yaml_does_not_crash_freshness(make_project):
    root = _dialogue_project(make_project)
    (root / "bible/characters/mira/voice/voice.yaml").write_text("description: [unclosed\n")
    assert _fresh(Project.load(root), "s01_sh01").dialogue == FRESH   # the engine can't be told: as before


def test_the_voice_reference_is_hashed_once_while_unchanged(make_project, monkeypatch):
    """Status reads call shot_freshness often: the reference.wav digest is cached like file_sha (by path, size
    and mtime_ns) and equals voice_hash."""
    root = _dialogue_project(make_project)
    ref = reference_path(root, "mira")
    ref.write_bytes(b"reference-audio, re-recorded")      # a new size: not cached yet
    reads = []
    real = Path.read_bytes

    def counting(self):
        if self.name == "reference.wav":
            reads.append(self)
        return real(self)

    monkeypatch.setattr(Path, "read_bytes", counting)
    for _ in range(3):
        assert _fresh(Project.load(root), "s01_sh01").dialogue == Freshness("stale", "voice changed")
    assert len(reads) == 1
    from filmkit.freshness import file_sha
    assert file_sha(ref) == voice_hash(root, "mira")


def test_dialogue_none_without_a_line_or_a_parseable_line_or_a_sidecar(make_project):
    root = _dialogue_project(make_project)
    _edit_shot(root, "s01_sh01", dialogue=None)
    assert _fresh(Project.load(root), "s01_sh01").dialogue == NONE
    _edit_shot(root, "s01_sh01", dialogue="no speaker here")
    assert _fresh(Project.load(root), "s01_sh01").dialogue == NONE
    _edit_shot(root, "s01_sh01", dialogue=f"GHOST: {LINE}")
    assert _fresh(Project.load(root), "s01_sh01").dialogue == NONE
    _edit_shot(root, "s01_sh01", dialogue=f"MIRA: {LINE}", approved={"dialogue": "d009"})
    assert _fresh(Project.load(root), "s01_sh01").dialogue == NONE
    _edit_shot(root, "s01_sh01", approved={})
    assert _fresh(Project.load(root), "s01_sh01").dialogue == NONE


# --- never writes --------------------------------------------------------------------

def test_freshness_never_writes(make_project):
    root = make_project()
    _edit_shot(root, "s01_sh01", approved={"keyframe": "k001", "video": "v001", "dialogue": "d001"},
               dialogue=f"MIRA: {LINE}")
    _edit_shot(root, "s01_sh02", approved={"keyframe": "k003", "dialogue": "d001"}, dialogue=f"TOM: {LINE}")
    # tom has a dialogue sidecar but no voice folder at all
    d = root / "takes/s01_sh02/dialogue"
    d.mkdir(parents=True)
    (d / "d001.json").write_text(DialogueTake(take_id="d001", shot_id="s01_sh02", outcome="ok", speaker="tom",
                                              text=LINE, engine="omnivoice", voice_hash="abc").model_dump_json())
    before = snapshot(root)
    p = Project.load(root)
    assert stale_set(p) == {"s01_sh02: dialogue": "voice changed"}
    assert stale_warnings(p) == ["s01_sh02: dialogue is stale (voice changed)"]
    for shot in p.shots:
        shot_freshness(p, shot)
    assert snapshot(root) == before
    assert not (root / "bible/characters/tom/voice").exists()
    assert not (root / "takes/s01_sh01").exists()
