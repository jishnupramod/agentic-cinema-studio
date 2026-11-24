from __future__ import annotations

import math
import os
import struct
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from filmkit.backends import BackendError
from filmkit.comfy.client import ComfyClient, ComfyError, combo_options
from filmkit.comfy.templates import Template, TemplateError, load_template

INSTRUMENTAL = "instrumental, no vocals"


@dataclass
class MusicJob:
    tags: str
    bpm: int
    key: str
    seconds: float
    seed: int
    out_dir: Path
    stem: str


class MusicBackend(Protocol):
    name: str

    def check(self, template: str) -> list[str]: ...

    def generate(self, job: MusicJob, template: str) -> Path: ...


class ComfyMusicBackend:
    name = "comfy"

    def __init__(self, client: ComfyClient, template_dirs: list[Path]):
        self.client = client
        self.template_dirs = template_dirs
        self._cache: dict[str, Template] = {}

    def _template(self, name: str) -> Template:
        if name not in self._cache:
            self._cache[name] = load_template(name, self.template_dirs)
        return self._cache[name]

    def check(self, template: str) -> list[str]:
        try:
            info = self.client.object_info()
        except ComfyError as e:
            return [str(e)]
        try:
            t = self._template(template)
        except TemplateError as e:
            return [str(e)]
        problems: list[str] = []
        for node in t.requires_nodes:
            if node not in info:
                problems.append(
                    f"template '{template}' needs node '{node}', which ComfyUI does not have "
                    "(custom node pack not installed?)")
        for m in t.requires_models:
            options = combo_options(info, m["node"], m["input"])
            if options is not None and m["file"] not in options:
                problems.append(
                    f"template '{template}' needs model file '{m['file']}' — download it on Setup or run "
                    f"acs setup models (or put it in models/{m['folder']} and restart ComfyUI), or set "
                    "`music: {enabled: false}` in story.yaml")
        return problems

    def generate(self, job: MusicJob, template: str) -> Path:
        tags = job.tags
        if "instrumental" not in tags.lower():
            tags = f"{tags}, {INSTRUMENTAL}" if tags.strip() else INSTRUMENTAL
        values = {"tags": tags, "lyrics": "[instrumental]", "seed": job.seed, "bpm": job.bpm,
                  "seconds": job.seconds, "keyscale": job.key}
        try:
            wf = self._template(template).fill(values, [])
            paths = self.client.run(wf, job.out_dir, job.stem)
        except (ComfyError, TemplateError) as e:
            raise BackendError(str(e)) from e
        if not paths:
            raise BackendError(f"ComfyUI produced no audio for '{job.stem}'")
        return paths[0]


class FakeMusicBackend:
    name = "fake"
    RATE = 48000

    def __init__(self, fail_stems: set[str] = frozenset()):
        self.fail_stems = set(fail_stems)
        self.jobs: list[MusicJob] = []

    def check(self, template: str) -> list[str]:
        return []

    def generate(self, job: MusicJob, template: str) -> Path:
        self.jobs.append(job)
        if job.stem in self.fail_stems:
            raise BackendError(f"fake music failure for '{job.stem}'")
        total = int(round(job.seconds * self.RATE))
        tone = max(0, total - 8 * self.RATE)
        amp = 32767 * 10 ** (-18 / 20)
        frames = bytearray()
        for i in range(total):
            v = int(amp * math.sin(2 * math.pi * 220 * i / self.RATE)) if i < tone else 0
            frames += struct.pack("<hh", v, v)
        job.out_dir.mkdir(parents=True, exist_ok=True)
        path = job.out_dir / f"{job.stem}.wav"
        tmp = path.with_suffix(".wav.tmp")
        with wave.open(str(tmp), "wb") as w:
            w.setnchannels(2)
            w.setsampwidth(2)
            w.setframerate(self.RATE)
            w.writeframes(bytes(frames))
        os.replace(tmp, path)
        return path
