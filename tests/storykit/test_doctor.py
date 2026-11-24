import yaml

from filmkit.comfy.templates import BUILTIN_DIR
from filmkit.scaffold import DEFAULT_TEMPLATES
from storykit.doctor import story_target
from storykit.project import StoryProject
from storykit.scaffold import new_story


def make(tmp_path, **cfg):
    root = new_story(tmp_path / "s", title="S", topic="a topic", script=None, aspect="16:9", minutes=1, style="")
    if cfg:
        data = yaml.safe_load((root / "story.yaml").read_text())
        for k, v in cfg.items():
            data[k] = {**data.get(k, {}), **v}
        (root / "story.yaml").write_text(yaml.safe_dump(data))
    return StoryProject.load(root)


def test_story_target(tmp_path):
    p = make(tmp_path)
    t = story_target(p)
    assert t.kind == "story" and t.template_dirs == [p.root / "workflows", BUILTIN_DIR]
    assert {u.template: u.needed_by for u in t.templates} == {
        DEFAULT_TEMPLATES["story_images"]: ["cast", "images"], DEFAULT_TEMPLATES["story_music"]: ["music"]}
    assert t.stages["comfyui"] == ["cast", "images", "music"]
    assert t.stages["ffmpeg"] == ["voice", "music", "sound", "render", "export"]
    assert t.stages["claude"] == ["write", "board", "cast", "images", "sound", "publish"]
    assert t.stages["voicestudio"] == ["cast", "voice", "music", "sound"] == t.stages["voice-runtime"]
    assert t.voice_runtime == p.story.voice.runtime and t.voice_overrides == []
    assert t.stages["stable-audio"] == ["sound"] and t.sound_runtime == p.story.sound.runtime


def test_story_target_music_and_sound_off(tmp_path):
    t = story_target(make(tmp_path, music={"enabled": False}, sound={"enabled": False}))
    assert [u.template for u in t.templates] == [DEFAULT_TEMPLATES["story_images"]]
    assert t.stages["comfyui"] == ["cast", "images"]
    assert t.sound_runtime is None and t.stages["stable-audio"] == []


def test_story_target_reads_voice_overrides_and_trims_stages(tmp_path):
    p = make(tmp_path, music={"enabled": False}, sound={"enabled": False})
    v = p.root / "cast" / "tom" / "voice"
    v.mkdir(parents=True)
    (v / "voice.yaml").write_text("description: x\nengine: voicestudio:omnivoice\n")
    bad = p.root / "cast" / "ann" / "voice"
    bad.mkdir(parents=True)
    (bad / "voice.yaml").write_text(": : not yaml [")
    t = story_target(p)
    assert t.voice_overrides == ["voicestudio:omnivoice"]
    assert t.stages["voice-runtime"] == ["cast", "voice"]
