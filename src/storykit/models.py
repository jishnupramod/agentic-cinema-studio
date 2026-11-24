from __future__ import annotations

from typing import Literal

from pydantic import Field, field_validator, model_validator

from filmkit.scaffold import DEFAULT_TEMPLATES
from filmkit.models import AudioConfig, SoundConfig, _Strict  # noqa: F401

Move = Literal["push_in", "pull_out", "pan_left", "pan_right", "pan_up", "pan_down", "still"]

_HEX = r"^#[0-9A-Fa-f]{6}$"


class ImagesConfig(_Strict):
    template: str = DEFAULT_TEMPLATES["story_images"]
    long_side: int = Field(default=1024, ge=256)
    short_side: int = Field(default=576, ge=256)
    takes_per_beat: int = Field(default=3, ge=1)
    sheet_candidates: int = Field(default=4, ge=1, le=8)
    check: bool = True
    review_px: int = Field(default=768, ge=128)


class TimingConfig(_Strict):
    lead_s: float = Field(default=0.3, ge=0)
    gap_s: float = Field(default=0.35, ge=0)
    tail_s: float = Field(default=0.5, ge=0)
    min_beat_s: float = Field(default=2.5, gt=0)
    title_s: float = Field(default=3.5, gt=0)
    chapter_s: float = Field(default=2.5, gt=0)
    crossfade_s: float = Field(default=0.5, ge=0, le=2)
    overlay_s: float = Field(default=3.0, gt=0)


class CardTheme(_Strict):
    font_serif: str = "SourceSerif4"
    font_sans: str = "Inter"
    font_display: str = "Oswald"
    ink: str = Field(default="#F4EFE6", pattern=_HEX)
    paper: str = Field(default="#15120F", pattern=_HEX)
    accent: str = Field(default="#C9A227", pattern=_HEX)


class StoryBrain(_Strict):
    model: str = "sonnet"
    effort: Literal["low", "medium", "high", "xhigh", "max"] | None = None
    timeout_s: int = Field(default=600, gt=0)


class MusicConfig(_Strict):
    enabled: bool = True
    template: str = DEFAULT_TEMPLATES["story_music"]
    candidates: int = Field(default=2, ge=1, le=6)
    bed_lufs: float = Field(default=-24.0, le=-10, ge=-40)
    duck_db: float = Field(default=12.0, ge=0, le=30)
    margin_s: float = Field(default=15.0, ge=0)
    min_gen_s: float = Field(default=30.0, ge=1)
    max_gen_s: float = Field(default=600.0, gt=30)
    gap_s: float = Field(default=3.0, gt=0)
    silence_db: float = -45.0
    max_vocal_words: int = 3


class Story(_Strict):
    title: str
    aspect: Literal["16:9", "9:16"] = "16:9"
    minutes: float = Field(default=5, gt=0, le=60)
    language: str = "en"
    style: str = ""
    negative: str = "blurry, deformed hands, extra limbs, watermark, text artifacts"
    pace: Literal["sparse", "normal", "dense"] = "normal"
    pronounce: dict[str, str] = Field(default_factory=dict)
    images: ImagesConfig = Field(default_factory=ImagesConfig)
    voice: AudioConfig = Field(default_factory=AudioConfig)
    cards: CardTheme = Field(default_factory=CardTheme)
    timing: TimingConfig = Field(default_factory=TimingConfig)
    captions: Literal["srt", "burn", "both"] | None = None
    brain: StoryBrain = Field(default_factory=StoryBrain)
    music: MusicConfig = Field(default_factory=MusicConfig)

    @field_validator("aspect", mode="before")
    @classmethod
    def _yaml_sexagesimal_aspect(cls, v):
        # YAML 1.1 reads an unquoted 16:9 as the base-60 number 969 and 9:16 as 556.
        if isinstance(v, int) and not isinstance(v, bool):
            return {969: "16:9", 556: "9:16"}.get(v, v)
        return v
    sound: SoundConfig = Field(default_factory=SoundConfig)
    comfy_url: str = "http://127.0.0.1:8188"
    job_timeout_s: int = 7200

    def output_size(self) -> tuple[int, int]:
        return (1920, 1080) if self.aspect == "16:9" else (1080, 1920)

    def draw_size(self) -> tuple[int, int]:
        long, short = self.images.long_side, self.images.short_side
        return (long, short) if self.aspect == "16:9" else (short, long)

    def sheet_size(self) -> tuple[int, int]:
        return (self.images.long_side, self.images.short_side)

    def captions_mode(self) -> str:
        if self.captions is not None:
            return self.captions
        return "both" if self.aspect == "9:16" else "srt"

    def voice_language(self) -> str:
        return self.language if self.voice.language == "auto" else self.voice.language


class CastEntry(_Strict):
    kind: Literal["character", "place", "voice"]
    name: str
    description: str = ""
    sheet: str | None = Field(default=None, pattern=r"^s\d{3,}$")


class Card(_Strict):
    type: Literal["title", "chapter", "term"]
    title: str = ""
    subtitle: str = ""
    heading: str = ""
    body: str = ""

    @model_validator(mode="after")
    def _check(self) -> "Card":
        if self.type in ("title", "chapter") and not self.title.strip():
            raise ValueError(f"a {self.type} card needs a title")
        if self.type == "term" and not self.heading.strip():
            raise ValueError("a term card needs a heading")
        return self


class Line(_Strict):
    speaker: str
    text: str
    take: str | None = Field(default=None, pattern=r"^t\d{3,}$")


class Beat(_Strict):
    id: str = Field(pattern=r"^b\d{3,}$")
    kind: Literal["image", "card"]
    units: list[str] = Field(default_factory=list)
    picture: str = ""
    cast: list[str] = Field(default_factory=list)
    move: Move = "push_in"
    overlay: str | None = None
    card: Card | None = None
    lines: list[Line] = Field(default_factory=list)
    hold: float | None = Field(default=None, gt=0)
    image: str | None = Field(default=None, pattern=r"^i\d{3,}$")

    @model_validator(mode="after")
    def _check(self) -> "Beat":
        if self.kind == "image":
            if self.card is not None:
                raise ValueError("an image beat has no card")
            if not self.picture.strip():
                raise ValueError("an image beat needs a picture")
            if len(self.cast) > 3:
                raise ValueError("an image beat has at most 3 cast entries")
            if bool(self.lines) == (self.hold is not None):
                raise ValueError("an image beat has a hold exactly when it has no lines")
        else:
            if self.card is None:
                raise ValueError("a card beat needs a card")
            if self.cast:
                raise ValueError("a card beat has no cast")
            if self.image is not None:
                raise ValueError("a card beat has no image")
            if self.overlay is not None:
                raise ValueError("a card beat has no overlay")
            if self.hold is not None:
                raise ValueError("a card beat has no hold")
            if self.card.type == "title" and self.lines:
                raise ValueError("a title card has no lines")
        return self


class Storyboard(_Strict):
    script_hash: str
    beats: list[Beat]

    @model_validator(mode="after")
    def _unique(self) -> "Storyboard":
        ids = [b.id for b in self.beats]
        dupes = sorted({i for i in ids if ids.count(i) > 1})
        if dupes:
            raise ValueError(f"duplicate beat ids: {', '.join(dupes)}")
        return self


class ImageProblem(_Strict):
    severity: Literal["blocker", "minor"]
    what: str


class ImageTake(_Strict):
    take_id: str = Field(pattern=r"^i\d{3,}$")
    beat: str
    outcome: Literal["ok", "failed"] = "ok"
    error: str | None = None
    file: str | None = None
    prompt: str
    negative: str
    seed: int
    template: str
    width: int
    height: int
    refs: list[str] = Field(default_factory=list)
    inputs_hash: str
    verdict: Literal["pass", "fail", "unchecked"] = "unchecked"
    problems: list[ImageProblem] = Field(default_factory=list)
    revision_of: str | None = None
    rationale: str = ""
    move_fix: str = ""
    elapsed_s: float | None = None
    created: str

    @property
    def blockers(self) -> int:
        return sum(1 for p in self.problems if p.severity == "blocker")

    @property
    def minors(self) -> int:
        return sum(1 for p in self.problems if p.severity == "minor")


class LineTake(_Strict):
    take_id: str = Field(pattern=r"^t\d{3,}$")
    beat: str
    line: int = Field(ge=1)
    outcome: Literal["ok", "failed"] = "ok"
    error: str | None = None
    file: str | None = None
    text_sent: str
    seed: int | None
    engine: str
    duration: float | None = None
    transcript: str | None = None
    wer: float | None = None
    rate: float | None = None
    verdict: Literal["pass", "fail", "unchecked"] = "unchecked"
    reasons: list[str] = Field(default_factory=list)
    inputs_hash: str
    elapsed_s: float | None = None
    created: str


class SheetTake(_Strict):
    take_id: str = Field(pattern=r"^s\d{3,}$")
    cast_id: str
    file: str
    prompt: str
    seed: int
    template: str
    width: int
    height: int
    refs: list[str] = Field(default_factory=list)
    created: str
