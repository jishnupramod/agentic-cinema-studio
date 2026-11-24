from __future__ import annotations

from pathlib import Path

import yaml

from filmkit.models import AudioConfig
from filmkit.project import atomic_write_text

from .models import MusicConfig, SoundConfig, Story
from .project import StoryError


def new_story(root: Path, *, title: str, topic: str | None, script: Path | None, aspect: str,
              minutes: float, style: str, script_text: str | None = None, music: bool = True,
              sound: bool = True) -> Path:
    if sum(x is not None for x in (topic, script, script_text)) != 1:
        raise StoryError("give exactly one of --topic or --script")
    root = Path(root)
    if root.exists() and (not root.is_dir() or any(root.iterdir())):
        raise StoryError(f"{root} already exists and is not empty")
    if script is not None:
        try:
            script_text = Path(script).read_text(encoding="utf-8")
        except OSError as e:
            raise StoryError(f"cannot read script {script}: {e}") from e
    try:
        story = Story(title=title, aspect=aspect, minutes=minutes, style=style,
                      music=MusicConfig(enabled=music), sound=SoundConfig(enabled=sound))
    except ValueError as e:
        raise StoryError(f"invalid story settings: {e}") from e
    root.mkdir(parents=True, exist_ok=True)
    dump = story.model_dump(mode="json")
    if story.voice.engine == "qwen3":            # the VoiceStudio-only fields mean nothing to the qwen3 runtime
        default = AudioConfig()
        for key in ("url", "effect_preset"):
            if dump["voice"].get(key) == getattr(default, key):
                del dump["voice"][key]
    atomic_write_text(root / "story.yaml", yaml.safe_dump(dump, sort_keys=False, allow_unicode=True))
    if topic is not None:
        atomic_write_text(root / "brief.md", topic.rstrip("\n") + "\n")
    else:
        (root / "script.md").write_bytes(script_text.encode("utf-8"))   # keep the bytes exactly
    for sub in ("cast", "beats", "export"):
        (root / sub).mkdir(exist_ok=True)
    return root
