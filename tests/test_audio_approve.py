import yaml

from filmkit.audio.approve import approve_dialogue, recommended_dialogue, shot_duration_for
from filmkit.audio.takes import DialogueTake, write_dialogue_take
from filmkit.audio.voices import VoiceSpec, reference_path, save_voice, voice_hash
from filmkit.models import BreakdownConfig, Film, Status, TakeRecord
from filmkit.project import Project, ProjectError

LINE = "It will reach the sea."


def _film(**breakdown_overrides):
    return Film(title="Test", keyframe_template="fake_image", video_template="fake_video",
                breakdown=BreakdownConfig(**breakdown_overrides))


# --- shot_duration_for -------------------------------------------------------------

def test_rounds_up_to_the_frame_grid():
    assert shot_duration_for(2.13, _film()) == 2.4375   # 2.43 s -> ceil to 39 frames @ 16fps


def test_clamps_to_min_shot_s():
    assert shot_duration_for(0.8, _film()) == 2.0


def test_clamps_to_max_shot_s():
    assert shot_duration_for(5, _film()) == 4.0


def test_lands_exactly_on_a_frame_boundary_without_rounding_up_again():
    # 32.0 s of speech at 16 fps is exactly 512 frames; float error must not push it to 513.
    assert shot_duration_for(31.7, _film(min_shot_s=0.1, max_shot_s=100)) == 32.0


# --- approve_dialogue: fixtures ------------------------------------------------------

def _setup(make_project, dialogue=None):
    root = make_project()
    dialogue = {"s01_sh01": f"MIRA: {LINE}"} if dialogue is None else dialogue
    shots = yaml.safe_load((root / "shots.yaml").read_text())
    for s in shots:
        if s["id"] in dialogue:
            s["dialogue"] = dialogue[s["id"]]
    (root / "shots.yaml").write_text(yaml.safe_dump(shots, sort_keys=False))
    save_voice(root, "mira", VoiceSpec(instruct="female, young", seed=7,
                                        ref_text="Hello there.", approved="a001"))
    path = reference_path(root, "mira")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"reference-audio")
    return root


def _dialogue_take(root, shot_id="s01_sh01", take_id="d001", **kw):
    fields = dict(take_id=take_id, shot_id=shot_id, outcome="ok", speaker="mira", text=LINE,
                  engine="omnivoice", voice_hash=voice_hash(root, "mira"), file=f"{take_id}.wav",
                  duration=2.13, verdict="pass")
    fields.update(kw)
    take = DialogueTake(**fields)
    write_dialogue_take(root, take)
    return take


def _video_take(project, shot_id="s01_sh01", take_id="v001"):
    d = project.take_dir(shot_id, "video")
    rec = TakeRecord(take_id=take_id, shot_id=shot_id, outcome="ok", file=f"{take_id}.mp4")
    (d / f"{take_id}.json").write_text(rec.model_dump_json())
    (d / f"{take_id}.mp4").write_bytes(b"video")


# --- approve_dialogue: before video exists -------------------------------------------

def test_approve_before_video_sets_duration_keeps_status_and_action(make_project):
    root = _setup(make_project)
    _dialogue_take(root)
    project = Project.load(root)
    before = project.shot("s01_sh01")
    assert before.status is Status.planned

    duration, warning = approve_dialogue(project, "s01_sh01", "d001")

    assert duration == 2.4375
    assert warning is None
    shot = Project.load(root).shot("s01_sh01")
    assert shot.duration == 2.4375
    assert shot.approved.dialogue == "d001"
    assert shot.status is Status.planned                       # never changed by dialogue
    assert shot.action == before.action                         # untouched


# --- approve_dialogue: after a video take exists --------------------------------------

def test_approve_after_video_leaves_duration_unchanged(make_project):
    root = _setup(make_project)
    _dialogue_take(root, duration=1.2)                          # + tail_s 0.3 = 1.5, fits
    project = Project.load(root)
    _video_take(project)
    project.update_shot("s01_sh01", lambda s: setattr(s, "duration", 2.0))

    project = Project.load(root)
    duration, warning = approve_dialogue(project, "s01_sh01", "d001")

    assert duration is None
    assert warning is None
    shot = Project.load(root).shot("s01_sh01")
    assert shot.duration == 2.0
    assert shot.approved.dialogue == "d001"


def test_approve_after_video_warns_when_the_line_no_longer_fits(make_project):
    root = _setup(make_project)
    _dialogue_take(root, duration=3.9)                          # + tail_s 0.3 = 4.2
    project = Project.load(root)
    _video_take(project)
    project.update_shot("s01_sh01", lambda s: setattr(s, "duration", 2.0))

    project = Project.load(root)
    duration, warning = approve_dialogue(project, "s01_sh01", "d001")

    assert duration is None
    assert warning == "line runs past the shot by 2.20 s"
    assert Project.load(root).shot("s01_sh01").duration == 2.0  # unchanged


# --- approve_dialogue: refusals --------------------------------------------------------

def test_approve_refuses_a_failed_take(make_project):
    root = _setup(make_project)
    _dialogue_take(root, outcome="failed", file=None, duration=None, verdict=None, error="boom")
    project = Project.load(root)
    try:
        approve_dialogue(project, "s01_sh01", "d001")
        assert False, "expected ProjectError"
    except ProjectError as e:
        assert "failed" in str(e)


def test_approve_allows_a_failed_verdict_take_chosen_by_hand(make_project):
    root = _setup(make_project)
    _dialogue_take(root, verdict="fail")
    project = Project.load(root)
    duration, warning = approve_dialogue(project, "s01_sh01", "d001")
    assert duration == 2.4375


def test_approve_refuses_an_unchecked_take(make_project):
    root = _setup(make_project)
    _dialogue_take(root, verdict=None)
    project = Project.load(root)
    try:
        approve_dialogue(project, "s01_sh01", "d001")
        assert False, "expected ProjectError"
    except ProjectError as e:
        assert "checked" in str(e)


def test_approve_rejects_a_mismatched_voice_hash(make_project):
    root = _setup(make_project)
    _dialogue_take(root, voice_hash="stale-hash")
    project = Project.load(root)
    try:
        approve_dialogue(project, "s01_sh01", "d001")
        assert False, "expected ProjectError"
    except ProjectError as e:
        assert "voice" in str(e)


def test_approve_rejects_mismatched_text(make_project):
    root = _setup(make_project)
    _dialogue_take(root, text="Something else entirely.")
    project = Project.load(root)
    try:
        approve_dialogue(project, "s01_sh01", "d001")
        assert False, "expected ProjectError"
    except ProjectError as e:
        assert "text" in str(e)


def test_approve_unknown_take_raises(make_project):
    root = _setup(make_project)
    project = Project.load(root)
    try:
        approve_dialogue(project, "s01_sh01", "d001")
        assert False, "expected ProjectError"
    except ProjectError as e:
        assert "d001" in str(e)


# --- recommended_dialogue ---------------------------------------------------------------

def test_recommended_dialogue_returns_the_passing_pick(make_project):
    root = _setup(make_project)
    _dialogue_take(root, verdict="pass")
    project = Project.load(root)
    assert recommended_dialogue(project, project.shot("s01_sh01")) == "d001"


def test_recommended_dialogue_none_when_already_approved(make_project):
    root = _setup(make_project)
    _dialogue_take(root, verdict="pass")
    project = Project.load(root)
    project.update_shot("s01_sh01", lambda s: setattr(s.approved, "dialogue", "d001"))
    project = Project.load(root)
    assert recommended_dialogue(project, project.shot("s01_sh01")) is None


def test_recommended_dialogue_none_when_no_line(make_project):
    root = _setup(make_project, dialogue={})
    project = Project.load(root)
    assert recommended_dialogue(project, project.shot("s01_sh01")) is None


def test_recommended_dialogue_none_when_not_passing(make_project):
    root = _setup(make_project)
    _dialogue_take(root, verdict="fail")
    project = Project.load(root)
    assert recommended_dialogue(project, project.shot("s01_sh01")) is None


# --- approve_dialogue: the take's length decides the shot's only when it is known ----------

def _failed_video_take(project, shot_id="s01_sh01", take_id="v001"):
    d = project.take_dir(shot_id, "video")
    rec = TakeRecord(take_id=take_id, shot_id=shot_id, outcome="failed", error="comfy crashed")
    (d / f"{take_id}.json").write_text(rec.model_dump_json())


def test_approve_with_an_unknown_take_length_keeps_the_duration_and_warns(make_project):
    root = _setup(make_project)
    _dialogue_take(root, duration=None, verdict="fail", reasons=["could not measure the take's length"])
    project = Project.load(root)
    before = project.shot("s01_sh01").duration

    duration, warning = approve_dialogue(project, "s01_sh01", "d001")

    assert duration is None
    assert warning == "take length unknown — shot length unchanged"
    shot = Project.load(root).shot("s01_sh01")
    assert shot.approved.dialogue == "d001"
    assert shot.duration == before


def test_approve_before_video_warns_when_the_line_is_longer_than_a_clip(make_project):
    root = _setup(make_project)
    _dialogue_take(root, duration=5.0, verdict="fail")         # + tail_s 0.3 = 5.3 > max_shot_s 4.0
    project = Project.load(root)

    duration, warning = approve_dialogue(project, "s01_sh01", "d001")

    assert duration == 4.0
    assert warning == "line runs past the shot by 1.30 s"
    assert Project.load(root).shot("s01_sh01").duration == 4.0


def test_a_failed_video_attempt_does_not_freeze_the_shot_length(make_project):
    root = _setup(make_project)
    _dialogue_take(root)
    project = Project.load(root)
    _failed_video_take(project)

    duration, warning = approve_dialogue(Project.load(root), "s01_sh01", "d001")

    assert duration == 2.4375
    assert warning is None
    assert Project.load(root).shot("s01_sh01").duration == 2.4375


# --- recommended_dialogue shares the loop's view of readiness --------------------------------

def test_recommended_dialogue_none_without_a_reference(make_project):
    root = _setup(make_project)
    _dialogue_take(root, verdict="pass")
    reference_path(root, "mira").unlink()
    project = Project.load(root)
    assert recommended_dialogue(project, project.shot("s01_sh01")) is None


def test_recommended_dialogue_none_when_the_voice_yaml_is_malformed(make_project):
    root = _setup(make_project)
    _dialogue_take(root, verdict="pass")
    (root / "bible/characters/mira/voice/voice.yaml").write_text("source: not-a-real-source\n")
    project = Project.load(root)
    assert recommended_dialogue(project, project.shot("s01_sh01")) is None
