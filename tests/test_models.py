import yaml
import pytest
from pydantic import ValidationError
from filmkit.models import BreakdownConfig, RenderMinutes, Shot, Status, Film, TakeRecord


def test_shot_defaults():
    s = Shot(id="s01_sh01", scene="s01", duration=4, action="Mira waves")
    assert s.status is Status.planned
    assert s.start_from == "keyframe"
    assert s.backend == "local"
    assert s.approved.keyframe is None and s.approved.video is None
    assert s.characters == []


def test_shot_rejects_bad_id_unknown_field_and_zero_duration():
    with pytest.raises(ValidationError):
        Shot(id="bad id/1", scene="s", duration=4, action="x")
    with pytest.raises(ValidationError):
        Shot(id="a", scene="s", duration=4, action="x", colour="red")
    with pytest.raises(ValidationError):
        Shot(id="a", scene="s", duration=0, action="x")


def test_film_defaults_and_keyframe_size():
    f = Film(title="T", keyframe_template="k", video_template="v")
    assert (f.fps, f.width, f.height) == (16, 832, 480)
    assert f.comfy_url == "http://127.0.0.1:8188"
    assert f.keyframe_size() == (1248, 720)  # 1.5x, snapped to multiples of 16
    assert f.end_frame_template == "wan22_flf_14b_lightning"


def test_shot_end_frame_accepts_none_hold_and_keyframe_take_id():
    assert Shot(id="a", scene="s", duration=4, action="x").end_frame is None
    assert Shot(id="a", scene="s", duration=4, action="x", end_frame="hold").end_frame == "hold"
    assert Shot(id="a", scene="s", duration=4, action="x", end_frame="k002").end_frame == "k002"


def test_shot_end_frame_rejects_non_keyframe_ids_and_junk():
    with pytest.raises(ValidationError):
        Shot(id="a", scene="s", duration=4, action="x", end_frame="v001")
    with pytest.raises(ValidationError):
        Shot(id="a", scene="s", duration=4, action="x", end_frame="banana")


def test_shot_dialogue_defaults_none_and_is_settable():
    s = Shot(id="a", scene="s", duration=4, action="x")
    assert s.dialogue is None
    s2 = Shot(id="a", scene="s", duration=4, action="x", dialogue="MIRA: Look!")
    assert s2.dialogue == "MIRA: Look!"


def test_approved_dialogue_defaults_none_and_is_settable():
    from filmkit.models import Approved

    a = Approved()
    assert a.dialogue is None
    a2 = Approved(dialogue="d001")
    assert a2.dialogue == "d001"


def test_audio_config_defaults():
    from filmkit.models import AudioConfig

    cfg = AudioConfig()
    assert cfg.url == "http://127.0.0.1:3900"
    assert cfg.engine == "qwen3"
    assert cfg.language == "auto"
    assert cfg.effect_preset == "raw"
    assert cfg.takes_per_line == 3
    assert cfg.candidates == 4
    assert cfg.max_wer == 0.15
    assert cfg.max_speedup == 1.15
    assert cfg.tail_s == 0.3
    assert cfg.timeout_s == 300


def test_audio_config_validation():
    from filmkit.models import AudioConfig

    with pytest.raises(ValidationError):
        AudioConfig(takes_per_line=0)
    with pytest.raises(ValidationError):
        AudioConfig(candidates=0)
    with pytest.raises(ValidationError):
        AudioConfig(candidates=9)
    AudioConfig(candidates=8)
    with pytest.raises(ValidationError):
        AudioConfig(max_wer=-0.01)
    with pytest.raises(ValidationError):
        AudioConfig(max_wer=1.01)
    with pytest.raises(ValidationError):
        AudioConfig(max_speedup=0.99)
    with pytest.raises(ValidationError):
        AudioConfig(max_speedup=1.51)
    with pytest.raises(ValidationError):
        AudioConfig(tail_s=-0.01)
    with pytest.raises(ValidationError):
        AudioConfig(tail_s=1.01)
    with pytest.raises(ValidationError):
        AudioConfig(timeout_s=0)


def test_film_audio_default_and_loads_without_audio_key():
    f = Film(title="T", keyframe_template="k", video_template="v")
    assert f.audio.engine == "qwen3"
    assert f.audio.takes_per_line == 3

    data = {"title": "T", "keyframe_template": "k", "video_template": "v"}
    assert Film.model_validate(data).audio.candidates == 4


def test_take_record_kind_from_id():
    r = TakeRecord(take_id="v003", shot_id="a", outcome="ok")
    assert r.kind == "video"
    assert TakeRecord(take_id="k001", shot_id="a", outcome="failed", error="boom").kind == "keyframe"


def test_film_brain_defaults():
    f = Film(title="T", keyframe_template="k", video_template="v")
    assert f.brain.model == "sonnet"
    assert f.brain.frames_per_clip == 10
    assert f.brain.image_px == 768
    assert f.brain.keyframe_takes == 4
    assert f.brain.video_takes == 2
    assert f.brain.max_retry_minutes == 120
    assert f.brain.min_duration_s == 2
    assert f.brain.call_timeout_s == 300
    assert f.brain.effort is None


def test_film_loads_without_brain_key():
    data = {"title": "T", "keyframe_template": "k", "video_template": "v"}
    f = Film.model_validate(data)
    assert f.brain.keyframe_takes == 4


def test_brain_config_validation():
    from filmkit.models import BrainConfig

    # Valid
    BrainConfig(model="opus", keyframe_takes=4)

    # frames_per_clip >= 2
    with pytest.raises(ValidationError):
        BrainConfig(frames_per_clip=1)

    # image_px >= 128
    with pytest.raises(ValidationError):
        BrainConfig(image_px=127)

    # keyframe_takes >= 1
    with pytest.raises(ValidationError):
        BrainConfig(keyframe_takes=0)

    # video_takes >= 1
    with pytest.raises(ValidationError):
        BrainConfig(video_takes=0)

    # max_retry_minutes >= 0
    with pytest.raises(ValidationError):
        BrainConfig(max_retry_minutes=-1)

    # min_duration_s > 0
    with pytest.raises(ValidationError):
        BrainConfig(min_duration_s=0)

    # call_timeout_s > 0
    with pytest.raises(ValidationError):
        BrainConfig(call_timeout_s=0)


def test_brain_config_effort():
    from filmkit.models import BrainConfig

    assert BrainConfig().effort is None
    for level in ("low", "medium", "high", "xhigh", "max"):
        assert BrainConfig(effort=level).effort == level
    with pytest.raises(ValidationError):
        BrainConfig(effort="turbo")


def test_take_overrides_end_frame_validation():
    from filmkit.models import TakeOverrides

    # Valid: None
    TakeOverrides()
    # Valid: "hold"
    TakeOverrides(end_frame="hold")
    # Valid: keyframe id
    TakeOverrides(end_frame="k002")

    # Invalid: video id (v001 is not allowed)
    with pytest.raises(ValidationError):
        TakeOverrides(end_frame="v001")

    # Invalid: junk
    with pytest.raises(ValidationError):
        TakeOverrides(end_frame="banana")


def test_take_overrides_is_empty():
    from filmkit.models import TakeOverrides

    assert TakeOverrides().is_empty() is True
    assert TakeOverrides(prompt="").is_empty() is True
    assert TakeOverrides(duration=None).is_empty() is True
    assert TakeOverrides(end_frame=None).is_empty() is True

    assert TakeOverrides(prompt="x").is_empty() is False
    assert TakeOverrides(duration=2).is_empty() is False
    assert TakeOverrides(end_frame="hold").is_empty() is False


def test_take_overrides_validation():
    from filmkit.models import TakeOverrides

    # duration > 0
    with pytest.raises(ValidationError):
        TakeOverrides(duration=0)
    with pytest.raises(ValidationError):
        TakeOverrides(duration=-1)

    # Valid positive duration
    TakeOverrides(duration=0.1)


def test_take_record_backward_compatibility_without_new_fields():
    # Old JSON without overrides, revision_of, rationale should still parse
    old_json = """{
      "take_id": "k001",
      "shot_id": "s01_sh01",
      "outcome": "ok",
      "file": "k001.png"
    }"""
    rec = TakeRecord.model_validate_json(old_json)
    assert rec.take_id == "k001"
    assert rec.overrides is None
    assert rec.revision_of is None
    assert rec.rationale is None


def test_take_record_with_overrides_roundtrip():
    from filmkit.models import TakeOverrides

    overrides = TakeOverrides(prompt="new prompt", duration=3.5, end_frame="hold")
    rec = TakeRecord(
        take_id="v002",
        shot_id="s01_sh01",
        outcome="ok",
        file="v002.mp4",
        overrides=overrides,
        revision_of="v001",
        rationale="better colors"
    )

    json_str = rec.model_dump_json()
    rec2 = TakeRecord.model_validate_json(json_str)

    assert rec2.take_id == "v002"
    assert rec2.overrides is not None
    assert rec2.overrides.prompt == "new prompt"
    assert rec2.overrides.duration == 3.5
    assert rec2.overrides.end_frame == "hold"
    assert rec2.revision_of == "v001"
    assert rec2.rationale == "better colors"


def test_render_minutes_defaults():
    rm = RenderMinutes()
    assert rm.keyframe == 1.2
    assert rm.video == {2: 6.5, 3: 12, 4: 23}


def test_render_minutes_validation():
    with pytest.raises(ValidationError):
        RenderMinutes(keyframe=-1)
    with pytest.raises(ValidationError):
        RenderMinutes(video={})
    with pytest.raises(ValidationError):
        RenderMinutes(video={0: 5})
    with pytest.raises(ValidationError):
        RenderMinutes(video={2: -1})


def test_render_minutes_video_keys_stay_int_when_parsed_from_yaml():
    data = yaml.safe_load("keyframe: 1\nvideo:\n  2: 5\n")
    rm = RenderMinutes.model_validate(data)
    assert rm.video == {2: 5.0}
    assert list(rm.video)[0] == 2 and isinstance(list(rm.video)[0], int)


def test_breakdown_config_defaults():
    cfg = BreakdownConfig()
    assert cfg.mode == "auto"
    assert cfg.pace == "normal"
    assert cfg.min_shot_s == 2
    assert cfg.max_shot_s == 4
    assert cfg.agent_max_turns == 40
    assert cfg.agent_budget_usd == 2.0
    assert cfg.render_minutes.keyframe == 1.2


def test_breakdown_config_validation():
    with pytest.raises(ValidationError):
        BreakdownConfig(min_shot_s=3, max_shot_s=2)
    BreakdownConfig(min_shot_s=3, max_shot_s=3)  # equal bounds are fine
    with pytest.raises(ValidationError):
        BreakdownConfig(min_shot_s=0)
    with pytest.raises(ValidationError):
        BreakdownConfig(max_shot_s=0)
    with pytest.raises(ValidationError):
        BreakdownConfig(agent_max_turns=0)
    with pytest.raises(ValidationError):
        BreakdownConfig(agent_budget_usd=0)
    with pytest.raises(ValidationError):
        BreakdownConfig(mode="bogus")
    with pytest.raises(ValidationError):
        BreakdownConfig(pace="bogus")


def test_film_breakdown_defaults_and_missing_key():
    f = Film(title="T", keyframe_template="k", video_template="v")
    assert f.breakdown.pace == "normal"

    data = {"title": "T", "keyframe_template": "k", "video_template": "v"}
    assert Film.model_validate(data).breakdown.mode == "auto"


def test_film_breakdown_render_minutes_int_keys_from_yaml():
    data = yaml.safe_load("""
title: T
keyframe_template: k
video_template: v
breakdown:
  render_minutes:
    keyframe: 1
    video:
      2: 5
""")
    f = Film.model_validate(data)
    assert f.breakdown.render_minutes.video == {2: 5.0}
    assert list(f.breakdown.render_minutes.video)[0] == 2


def test_film_sheets_defaults_and_bounds():
    from filmkit.models import Film, SheetsConfig
    film = Film(title="T", keyframe_template="k", video_template="v")
    assert film.sheets.candidates == 4
    import pytest
    from pydantic import ValidationError
    for bad in (0, 9):
        with pytest.raises(ValidationError):
            SheetsConfig(candidates=bad)


def test_film_has_sound_config_with_storykit_defaults(tmp_path):
    from filmkit.models import Film, SoundConfig
    from storykit.models import SoundConfig as StorySound
    f = Film(title="T", keyframe_template="k", video_template="v")
    assert f.sound == SoundConfig() and f.sound.enabled and f.sound.ambience_lufs == -34
    assert StorySound is SoundConfig
