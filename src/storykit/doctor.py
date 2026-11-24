"""A story's doctor target: which templates, services and stages this story uses (see filmkit.doctor)."""
from __future__ import annotations

from filmkit.comfy.templates import BUILTIN_DIR
from filmkit.doctor import DoctorTarget, TemplateUse, merge_uses, overrides_in

from .project import StoryProject


def story_target(project: StoryProject) -> DoctorTarget:
    s = project.story
    music, sound = s.music.enabled, s.sound.enabled
    uses = [TemplateUse(s.images.template, ["cast", "images"], "pictures and cast sheets")]
    if music:
        uses.append(TemplateUse(s.music.template, ["music"], "music"))
    comfy = ["cast", "images"] + (["music"] if music else [])
    voice_stages = ["cast", "voice"] + (["music"] if music else []) + (["sound"] if sound else [])
    return DoctorTarget(
        kind="story", comfy_url=s.comfy_url, template_dirs=[project.root / "workflows", BUILTIN_DIR],
        templates=merge_uses(uses), voice_url=s.voice.url, voice_engine=s.voice.engine,
        sound_runtime=s.sound.runtime if sound else None, voice_runtime=s.voice.runtime,
        voice_overrides=overrides_in(sorted((project.root / "cast").glob("*/voice"))),
        stages={"ffmpeg": ["voice", "music", "sound", "render", "export"],
                "claude": ["write", "board", "cast", "images", "sound", "publish"],
                "comfyui": comfy, "comfy-nodes": list(comfy),
                "voice-runtime": voice_stages, "voicestudio": list(voice_stages), "stable-audio": ["sound"] if sound else []})
