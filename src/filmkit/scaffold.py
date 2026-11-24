from __future__ import annotations

from pathlib import Path

import yaml

from .models import AudioConfig, BreakdownConfig, SheetsConfig
from .project import ProjectError

SCRIPT_PLACEHOLDER = "Write your screenplay here."

_SHOTS = [
    {"id": "s01_sh01", "scene": "s01", "duration": 4, "characters": ["hero"], "location": "home",
     "action": "Hero opens the front door and looks up at the sky", "camera": "wide shot, static"},
    {"id": "s01_sh02", "scene": "s01", "duration": 3, "characters": ["hero", "friend"],
     "action": "Friend runs up and hands Hero a folded map", "camera": "medium two-shot, slow push-in"},
    {"id": "s01_sh03", "scene": "s01", "duration": 3, "characters": ["hero", "friend"],
     "action": "They unfold the map together", "camera": "continues the previous shot",
     "start_from": "previous_shot"},
]


def _dump(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True))


# The templates a new project gets. storykit's ImagesConfig / MusicConfig take their defaults from here too, so the
# doctor can check the machine for new projects without filmkit importing storykit.
DEFAULT_TEMPLATES = {
    "keyframe": "qwen_edit_2509_lightning",
    "video": "wan22_i2v_14b_lightning",
    "end_frame": "wan22_flf_14b_lightning",
    "story_images": "qwen_edit_2511_lightning_2x",
    "story_music": "ace_step_15_turbo",
}


def init_project(root: Path, title: str = "Untitled Film", blank: bool = False) -> None:
    root = Path(root)
    if (root / "film.yaml").exists():
        raise ProjectError(f"{root} already contains a film.yaml")
    _dump(root / "film.yaml", {
        "title": title, "fps": 16, "width": 832, "height": 480, "keyframe_scale": 1.5,
        "keyframe_template": DEFAULT_TEMPLATES["keyframe"], "video_template": DEFAULT_TEMPLATES["video"],
        "end_frame_template": DEFAULT_TEMPLATES["end_frame"],
        "comfy_url": "http://127.0.0.1:8188", "job_timeout_s": 7200,
        "brain": {
            "model": "sonnet",
            "frames_per_clip": 10,
            "image_px": 768,
            "keyframe_takes": 4,
            "video_takes": 2,
            "max_retry_minutes": 120,
            "min_duration_s": 2,
            "call_timeout_s": 300
        },
        # model_dump() (not mode="json") keeps render_minutes.video keys as ints, matching
        # how YAML parses them back on load.
        "breakdown": BreakdownConfig().model_dump(),
        "audio": AudioConfig().model_dump(),
        "sheets": SheetsConfig().model_dump()})
    (root / "script.md").write_text(f"# {title}\n\n{SCRIPT_PLACEHOLDER}\n")
    _dump(root / "bible/style/style.yaml", {
        "preamble": "hand-drawn 2D animation, soft watercolor backgrounds, clean ink outlines",
        "negative": "photorealistic, 3d render, blurry, text, watermark, extra limbs",
        "reminder": "hand-drawn 2D animation"})
    if blank:
        (root / "bible/characters").mkdir(parents=True, exist_ok=True)
        (root / "bible/locations").mkdir(parents=True, exist_ok=True)
        (root / "workflows").mkdir(parents=True, exist_ok=True)
        _dump(root / "shots.yaml", [])
        return
    for cid, name, tokens in [
        ("hero", "Hero", "Hero, a ten-year-old girl with short black hair, yellow raincoat, red boots"),
        ("friend", "Friend", "Friend, a lanky boy with curly brown hair, blue striped sweater, round glasses"),
    ]:
        _dump(root / f"bible/characters/{cid}/character.yaml", {"name": name, "description": "", "tokens": tokens})
        (root / f"bible/characters/{cid}/refs").mkdir(parents=True, exist_ok=True)
    _dump(root / "bible/locations/home/location.yaml",
          {"name": "Home", "tokens": "a small cottage at the edge of a pine forest, overcast morning"})
    (root / "bible/locations/home/refs").mkdir(parents=True, exist_ok=True)
    _dump(root / "shots.yaml", _SHOTS)
    (root / "workflows").mkdir(exist_ok=True)
