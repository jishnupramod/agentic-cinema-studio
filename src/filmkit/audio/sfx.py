"""Text-to-sound shared by storykit (ambience and spot effects) and filmkit: Stability's Stable Audio 3
runtime run as a subprocess, and an instant fake for tests and dry runs. ComfyUI is not used: its SA3 decoder turns
every take into broadband noise on Apple Silicon (Comfy-Org/ComfyUI#16087)."""

from __future__ import annotations

import math
import os
import random
import struct
import subprocess
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from ..backends import BackendError
from ..hf import LICENCE_URL

MAX_SEED = 2 ** 31
_GATED = ("GatedRepoError", "is restricted")


class SoundBackendDown(BackendError):
    """The backend as a whole cannot work (runtime missing or broken, licence not accepted, hung): trying the
    next take would fail the same way, so a run stops with this message."""


@dataclass
class SoundJob:
    prompt: str
    seconds: float
    seed: int
    out: Path


class SoundBackend(Protocol):
    name: str

    def check(self) -> list[str]: ...

    def generate(self, job: SoundJob) -> Path: ...


class StableAudioBackend:
    name = "stable-audio"

    def __init__(self, runtime: Path | str, model: str = "small-sfx", timeout_s: int = 300,
                 config_file: str = "story.yaml") -> None:
        self.config_file = config_file
        self.runtime = Path(runtime).expanduser()
        self.model = model
        self.timeout_s = timeout_s

    @property
    def executable(self) -> Path:
        return self.runtime / ".venv" / "bin" / "stable-audio"

    def check(self) -> list[str]:
        if not self.executable.is_file():
            return [f"no Stable Audio runtime at {self.runtime} — install it on Setup or run acs setup stable-audio, "
                    f"or set `sound: {{enabled: false}}` in {self.config_file}"]
        return []

    def argv(self, job: SoundJob, out: Path) -> list[str]:
        return [str(self.executable), "--model", self.model, "-p", job.prompt, "--duration", f"{job.seconds:g}",
                "--seed", str(job.seed), "-o", str(out)]

    def generate(self, job: SoundJob) -> Path:
        problems = self.check()
        if problems:
            raise SoundBackendDown(problems[0])
        out = Path(job.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_name(out.stem + ".part.wav")
        tmp.unlink(missing_ok=True)
        try:
            r = subprocess.run(self.argv(job, tmp), cwd=self.runtime, stdin=subprocess.DEVNULL,
                               capture_output=True, text=True, timeout=self.timeout_s)
        except subprocess.TimeoutExpired as e:
            tmp.unlink(missing_ok=True)
            raise SoundBackendDown(f"Stable Audio took longer than {self.timeout_s} s for '{out.stem}'") from e
        except OSError as e:
            tmp.unlink(missing_ok=True)
            raise SoundBackendDown(f"cannot run {self.executable}: {e}") from e
        text = f"{r.stdout or ''}\n{r.stderr or ''}"
        failed = r.returncode != 0 or not tmp.is_file()
        if failed and any(marker in text for marker in _GATED):
            tmp.unlink(missing_ok=True)
            from .. import hf
            hf.forget_access()      # the next run skips sound until the Setup page's check passes again
            raise SoundBackendDown(f"Stable Audio 3 needs its licence accepted: open {LICENCE_URL} signed in as the "
                                   "Hugging Face account this Mac uses, accept the Stability AI Community License, "
                                   "then sign in on the Setup page (or run acs setup huggingface)")
        if failed:
            tmp.unlink(missing_ok=True)
            tail = " | ".join(line.strip() for line in text.strip().splitlines()[-3:])
            raise BackendError(f"Stable Audio failed for '{out.stem}' (exit {r.returncode}): {tail}")
        os.replace(tmp, out)
        return out


class FakeSoundBackend:
    """Instant 44.1 kHz stereo WAVs: a soft tone with noise, then `tail_s` of silence."""
    name = "fake"
    RATE = 44100

    def __init__(self, fail_stems: set[str] = frozenset(), tail_s: float = 0.5) -> None:
        self.fail_stems = set(fail_stems)
        self.tail_s = tail_s
        self.jobs: list[SoundJob] = []

    def check(self) -> list[str]:
        return []

    def generate(self, job: SoundJob) -> Path:
        self.jobs.append(job)
        out = Path(job.out)
        if out.stem in self.fail_stems:
            raise BackendError(f"fake sound failure for '{out.stem}'")
        total = int(round(job.seconds * self.RATE))
        tail = min(total, int(round(self.tail_s * self.RATE)))
        rng = random.Random(job.seed)
        amp = 32767 * 10 ** (-20 / 20)
        second = b"".join(struct.pack("<hh", v, v) for v in (
            int(amp * (0.6 * math.sin(2 * math.pi * 330 * i / self.RATE) + 0.4 * (rng.random() * 2 - 1)))
            for i in range(self.RATE)))
        sound = total - tail
        body = (second * (sound // self.RATE + 1))[:sound * 4]
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_name(out.stem + ".part.wav")
        with wave.open(str(tmp), "wb") as w:
            w.setnchannels(2)
            w.setsampwidth(2)
            w.setframerate(self.RATE)
            w.writeframes(body + b"\x00" * (tail * 4))
        os.replace(tmp, out)
        return out
