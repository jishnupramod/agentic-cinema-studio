from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

from ..media import make_test_clip
from . import BackendError, ImageJob, Problem, TemplateInfo, VideoJob


class FakeBackend:
    """Instant placeholder media, for tests and dry runs (ACS_FAKE=1)."""
    name = "fake"

    def __init__(self, fail_stems: set[str] | None = None):
        self.fail_stems = fail_stems or set()
        self.calls: list[ImageJob | VideoJob] = []

    def check(self, templates: list[str]) -> list[Problem]:
        return []

    def template_info(self, template: str) -> TemplateInfo:
        # No real manifest to consult, so guess kind from the name. Check video-family
        # indicators first (the builtin video templates' names don't contain "video" at all,
        # e.g. wan22_i2v_14b_lightning, wan21_t2v_1_3b, wan22_flf_14b_lightning) and default to
        # "image" otherwise.
        is_video = any(tok in template for tok in ("video", "vid", "i2v", "t2v", "flf"))
        return TemplateInfo(kind="video" if is_video else "image", max_refs=3,
                            models=["fake-model"], frame_multiple=4, frame_offset=1, max_frames=121,
                            has_end_image="flf" in template)

    def _maybe_fail(self, job) -> None:
        # matches "k001" (any shot) or "<shot_id>/k001" (pipeline layout: takes/<shot>/<kind>/)
        scoped = f"{job.out_dir.parent.name}/{job.stem}"
        if job.stem in self.fail_stems or scoped in self.fail_stems:
            raise BackendError(f"injected failure for {job.stem}")

    def generate_image(self, job: ImageJob) -> list[Path]:
        self.calls.append(job)
        self._maybe_fail(job)
        job.out_dir.mkdir(parents=True, exist_ok=True)
        img = Image.new("RGB", (job.width, job.height), (job.seed % 255, 120, 160))
        ImageDraw.Draw(img).text((8, 8), f"{job.stem} seed={job.seed}", fill="white")
        out = job.out_dir / f"{job.stem}.png"
        img.save(out)
        return [out]

    def generate_video(self, job: VideoJob) -> list[Path]:
        self.calls.append(job)
        self._maybe_fail(job)
        out = job.out_dir / f"{job.stem}.mp4"
        make_test_clip(out, job.frames, job.fps, job.width, job.height)
        return [out]
