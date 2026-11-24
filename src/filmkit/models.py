from __future__ import annotations

import re
from enum import Enum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

_END_FRAME_RE = re.compile(r"^k\d{3,}$")


def _check_end_frame(v: str | None) -> str | None:
    r"""Validator for end_frame field: must be 'hold' or a keyframe take id (k\d{3,})."""
    if v is not None and v != "hold" and not _END_FRAME_RE.match(v):
        raise ValueError("end_frame must be 'hold' or a keyframe take id like 'k002'")
    return v


class Status(str, Enum):
    planned = "planned"
    keyframe_ready = "keyframe_ready"
    keyframe_approved = "keyframe_approved"
    video_ready = "video_ready"
    approved = "approved"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Approved(_Strict):
    keyframe: str | None = None
    video: str | None = None
    dialogue: str | None = None


class BrainConfig(_Strict):
    model: str = "sonnet"
    # How hard the reviewer thinks per call. Unset leaves the CLI's own default alone.
    effort: Literal["low", "medium", "high", "xhigh", "max"] | None = None
    frames_per_clip: int = Field(default=10, ge=2)
    image_px: int = Field(default=768, ge=128)
    keyframe_takes: int = Field(default=4, ge=1)
    video_takes: int = Field(default=2, ge=1)
    max_retry_minutes: float = Field(default=120, ge=0)
    min_duration_s: float = Field(default=2, gt=0)
    call_timeout_s: int = Field(default=300, gt=0)


class TakeOverrides(_Strict):
    prompt: str | None = None
    duration: float | None = Field(default=None, gt=0)
    end_frame: str | None = None

    @field_validator("end_frame")
    @classmethod
    def _validate_end_frame(cls, v: str | None) -> str | None:
        return _check_end_frame(v)

    def is_empty(self) -> bool:
        """Return True if all override fields are None or empty string."""
        return (
            (self.prompt is None or self.prompt == "") and
            self.duration is None and
            self.end_frame is None
        )


class Shot(_Strict):
    id: str = Field(pattern=r"^[A-Za-z0-9_-]+$")
    scene: str
    duration: float = Field(gt=0)
    characters: list[str] = []
    location: str | None = None
    action: str
    camera: str = ""
    dialogue: str | None = None
    start_from: Literal["keyframe", "previous_shot"] = "keyframe"
    end_frame: str | None = None  # "hold" (end on the same keyframe it starts from) or a keyframe take id
    backend: str = "local"
    status: Status = Status.planned
    approved: Approved = Field(default_factory=Approved)

    @field_validator("end_frame")
    @classmethod
    def _validate_end_frame(cls, v: str | None) -> str | None:
        return _check_end_frame(v)


class RenderMinutes(_Strict):
    keyframe: float = Field(default=1.2, ge=0)
    video: dict[int, float] = Field(default_factory=lambda: {2: 6.5, 3: 12, 4: 23})

    @field_validator("video")
    @classmethod
    def _validate_video(cls, v: dict[int, float]) -> dict[int, float]:
        if not v:
            raise ValueError("video must not be empty")
        for k, minutes in v.items():
            if k <= 0:
                raise ValueError("video keys must be > 0")
            if minutes < 0:
                raise ValueError("video values must be >= 0")
        return v


class BreakdownConfig(_Strict):
    mode: Literal["auto", "scenes", "single", "agent"] = "auto"
    pace: Literal["sparse", "normal", "dense"] = "normal"
    min_shot_s: float = Field(default=2, gt=0)
    max_shot_s: float = Field(default=4, gt=0)
    agent_max_turns: int = Field(default=40, ge=1)
    agent_budget_usd: float = Field(default=2.0, gt=0)
    render_minutes: RenderMinutes = Field(default_factory=RenderMinutes)

    @model_validator(mode="after")
    def _validate_shot_bounds(self) -> "BreakdownConfig":
        if self.max_shot_s < self.min_shot_s:
            raise ValueError("max_shot_s must be >= min_shot_s")
        return self


class AudioConfig(_Strict):
    url: str = "http://127.0.0.1:3900"
    runtime: str = "~/qwen3-voice"
    engine: str = "qwen3"
    language: str = "auto"
    effect_preset: str = "raw"
    takes_per_line: int = Field(default=3, ge=1)
    candidates: int = Field(default=4, ge=1, le=8)
    max_wer: float = Field(default=0.15, ge=0, le=1)
    max_speedup: float = Field(default=1.15, ge=1, le=1.5)
    tail_s: float = Field(default=0.3, ge=0, le=1)
    timeout_s: int = Field(default=300, gt=0)


class SheetsConfig(_Strict):
    candidates: int = Field(default=4, ge=1, le=8)


class SoundConfig(_Strict):
    enabled: bool = True
    runtime: str = "~/stable-audio-3"
    model: str = "small-sfx"
    candidates: int = Field(default=2, ge=1, le=6)
    ambience_lufs: float = Field(default=-34.0, ge=-50, le=-10)
    effect_lufs: float = Field(default=-28.0, ge=-50, le=-10)
    duck_db: float = Field(default=6.0, ge=0, le=30)
    max_words: int = Field(default=2, ge=0)
    gap_s: float = Field(default=3.0, gt=0)
    silence_db: float = -50.0
    timeout_s: int = Field(default=300, gt=0)


class Film(_Strict):
    title: str
    fps: int = 16
    width: int = 832
    height: int = 480
    keyframe_scale: float = 1.5
    keyframe_template: str
    video_template: str
    end_frame_template: str = "wan22_flf_14b_lightning"
    default_backend: str = "local"
    comfy_url: str = "http://127.0.0.1:8188"
    job_timeout_s: int = 7200
    brain: BrainConfig = Field(default_factory=BrainConfig)
    breakdown: BreakdownConfig = Field(default_factory=BreakdownConfig)
    audio: AudioConfig = Field(default_factory=AudioConfig)
    sheets: SheetsConfig = Field(default_factory=SheetsConfig)
    sound: SoundConfig = Field(default_factory=SoundConfig)

    def keyframe_size(self) -> tuple[int, int]:
        def snap(v: float) -> int:
            return max(16, int(round(v / 16)) * 16)
        return snap(self.width * self.keyframe_scale), snap(self.height * self.keyframe_scale)


class Style(_Strict):
    preamble: str
    negative: str = ""
    reminder: str = ""


class Character(_Strict):
    name: str
    description: str = ""
    tokens: str


class Location(_Strict):
    name: str
    tokens: str


class TakeRecord(_Strict):
    take_id: str = Field(pattern=r"^[kv]\d{3,}$")
    shot_id: str
    outcome: Literal["ok", "failed"]
    error: str | None = None
    file: str | None = None            # media filename inside the take dir
    source: Literal["generated", "chained"] = "generated"
    source_keyframe: str | None = None  # for video takes: keyframe take id used
    end_keyframe: str | None = None     # for video takes: keyframe take id used as the end frame, if any
    prompt: str = ""
    negative: str = ""
    seed: int | None = None
    template: str | None = None
    models: list[str] = []
    refs: list[str] = []
    width: int | None = None
    height: int | None = None
    frames: int | None = None
    fps: int | None = None
    backend: str | None = None
    elapsed_s: float | None = None
    created: str | None = None         # ISO timestamp
    overrides: TakeOverrides | None = None
    revision_of: str | None = None
    rationale: str | None = None
    basis: dict[str, str] | None = None  # digests of what you control, see filmkit.freshness

    @property
    def kind(self) -> Literal["keyframe", "video"]:
        return "keyframe" if self.take_id.startswith("k") else "video"


class SheetRecord(_Strict):
    """One reference-sheet candidate, saved as bible/<characters|locations>/<id>/sheets/sNNN.json."""
    take_id: str = Field(pattern=r"^s\d{3,}$")
    subject: Literal["character", "location"]
    subject_id: str
    outcome: Literal["ok", "failed"]
    error: str | None = None
    file: str | None = None
    prompt: str
    negative: str = ""
    seed: int
    template: str
    width: int
    height: int
    refs: list[str] = []
    description_override: str | None = None   # round 2: the brain's rewrite, used in place of the bible text
    round: int = Field(default=1, ge=1, le=2)
    backend: str | None = None
    elapsed_s: float | None = None
    created: str


class SheetPickRecord(_Strict):
    """The brain's latest recommendation for one subject, saved as sheets/pick.json."""
    status: Literal["recommended", "needs_you", "unreviewed", "failed"]
    take_id: str | None = None
    reason: str = ""
    description_rewrite: str = ""
    candidates: list[str] = []
    round: int = 1
    created: str


class SheetApproval(_Strict):
    """Which candidate is in refs/ as 00_sheet.*, saved as sheets/approved.json."""
    take_id: str
    approved: str
