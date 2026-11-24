"""The two model sets ACS downloads: the story set (what every story needs, fetched by default) and the film set
(fetched only when films are wanted). Sizes come from each template's manifest (`source.bytes`)."""
from __future__ import annotations

import math
from pathlib import Path
from typing import Iterable

from .audio.qwen3 import runtime_python
from .audio.sfx import StableAudioBackend
from .comfy.templates import BUILTIN_DIR
from .setup import missing_files, wanted_files

STORY_SET: tuple[str, ...] = ("qwen_edit_2511_lightning_2x", "ace_step_15_turbo")
FILM_SET: tuple[str, ...] = ("qwen_edit_2509_lightning", "wan22_i2v_14b_lightning", "wan22_flf_14b_lightning")
BYTES_PER_SECOND = 25 * 10 ** 6          # "a fast connection" for the rough download time
VOICE_RUNTIME_BYTES = 10 * 10 ** 9       # the voice runtime's models (see filmkit.setup.install_voice_runtime)
STABLE_AUDIO_BYTES = 33 * 10 ** 8        # Stable Audio's model, fetched on the first sound (see the doctor's note)


def set_bytes(templates: Iterable[str], template_dirs: list[Path], models_dir: Path | str | None) -> int:
    """Bytes still to download for these templates: every file without a models folder to look in."""
    files = wanted_files(list(templates), template_dirs)
    if models_dir:
        files = missing_files(files, Path(models_dir))
    return sum(f.bytes for f in files)


def minutes_for(n_bytes: int) -> int:
    """About how many minutes a download of n_bytes takes on a fast connection, rounded up."""
    return math.ceil(n_bytes / BYTES_PER_SECOND / 60) if n_bytes > 0 else 0


def download_bytes(models_dir: Path | str | None, voice_runtime: Path | str, sound_runtime: Path | str | None, *,
                   films: bool = False) -> int:
    """Everything `acs setup stories` (plus the film models when `films`) still has to download: the missing
    model files, the voice runtime's models when it isn't installed, and Stable Audio's model when Stable Audio
    isn't installed. The studio's confirm, the CLI's confirm and the doctor's disk row all use this number."""
    n = set_bytes((*STORY_SET, *FILM_SET) if films else STORY_SET, [BUILTIN_DIR], models_dir)
    if not runtime_python(voice_runtime).is_file():
        n += VOICE_RUNTIME_BYTES
    if sound_runtime is not None and StableAudioBackend(sound_runtime).check():
        n += STABLE_AUDIO_BYTES
    return n


def download_line(n_bytes: int) -> str:
    """The size-and-time line shown before a download starts."""
    m = minutes_for(n_bytes)
    return f"This downloads about {n_bytes / 1e9:.1f} GB — about {m} minute{'' if m == 1 else 's'} on a fast connection."


def film_only_files(template_dirs: list[Path] | None = None):
    dirs = template_dirs or [BUILTIN_DIR]
    story = {(f.folder, f.file) for f in wanted_files(list(STORY_SET), dirs)}
    return [f for f in wanted_files(list(FILM_SET), dirs) if (f.folder, f.file) not in story]


def films_wanted(root: Path | None, models_dir: Path | str | None) -> bool:
    """True when a film project exists under root, or any file only films use is already in the models folder."""
    if root is not None and any(Path(root).glob("films/*/film.yaml")):
        return True
    if not models_dir:
        return False
    return any((Path(models_dir) / f.folder / f.file).is_file() for f in film_only_files())
