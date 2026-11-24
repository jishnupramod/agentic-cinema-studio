"""One-click fixes for what the doctor finds: install the Stable Audio and voice runtimes, download missing model files, and
install ffmpeg. Library only (`acs setup …` parses and prints). The OS commands (git, uv, brew) are named only
here, so the cross-platform cleanup has one place to change.

ACS_FAKE_SETUP=1 simulates each one offline (tests and the studio's smoke runs)."""
from __future__ import annotations

from filmkit.env import env_flag

import errno
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .audio.qwen3 import runtime_python, worker_path
from .hf import LICENCE_URL
from .comfy.templates import TemplateError, load_template

COMMIT = "3a82c807b69cf4b7c5c05270011a5d5e47abac18"
REPO_URL = "https://github.com/Stability-AI/stable-audio-3.git"
GIB = 1024 ** 3
STAGING = ".filmkit_downloads"

Log = Callable[[str], None]
Run = Callable[..., int]                      # (argv, cwd=None) -> exit code; output goes to our stdout
Which = Callable[[str], str | None]
Download = Callable[[str, str, Path], Path]   # (repo, path in repo, staging dir) -> the downloaded file


class SetupError(Exception):
    """A fix that could not be done; the message is one plain line saying why."""


def _fake() -> bool:
    return env_flag("FAKE_SETUP")


def _fake_stub(exe: Path) -> None:
    """Fake installs only create a stub where nothing is: never overwrite, never write through a symlink."""
    if exe.exists() or exe.is_symlink():
        return
    exe.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(exe, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o755)   # O_EXCL fails on any symlink, dangling too
    with os.fdopen(fd, "w") as f:
        f.write("#!/bin/sh\nexit 0\n")


def _run(argv: list[str], cwd: Path | None = None) -> int:
    try:
        return subprocess.run(argv, cwd=cwd, stdin=subprocess.DEVNULL).returncode
    except OSError as e:
        raise SetupError(f"can't run {argv[0]}: {e}") from e


def _gb(n: int) -> str:
    return f"{n / 1e9:.1f}"


# --- models ----------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class ModelFile:
    folder: str
    file: str
    repo: str | None
    path: str | None
    bytes: int


def wanted_files(templates: list[str], template_dirs: list[Path]) -> list[ModelFile]:
    seen: dict[tuple[str, str], ModelFile] = {}
    for name in templates:
        try:
            t = load_template(name, template_dirs)
        except TemplateError as e:
            raise SetupError(str(e)) from e
        for m in t.requires_models:
            src = m.get("source") or {}
            key = (m["folder"], m["file"])
            seen.setdefault(key, ModelFile(m["folder"], m["file"], src.get("repo"), src.get("path"),
                                           int(src.get("bytes", 0))))
    return list(seen.values())


def missing_files(files: list[ModelFile], models_dir: Path) -> list[ModelFile]:
    return [f for f in files if not (Path(models_dir) / f.folder / f.file).is_file()]


def free_space(path: Path) -> int:
    """Free bytes on the disk holding `path`. A simulated setup writes only tiny placeholder files, so it never
    depends on the real disk (tests replace this function too)."""
    if _fake():
        return 10 ** 13
    return shutil.disk_usage(path).free


def _hf_download(repo: str, path: str, staging: Path) -> Path:
    from huggingface_hub import hf_hub_download
    return Path(hf_hub_download(repo_id=repo, filename=path, local_dir=staging))


def _fake_download(repo: str, path: str, staging: Path) -> Path:
    f = Path(staging) / path
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(b"fake model\n")
    return f


def _download_error(f: ModelFile, e: Exception) -> str:
    status = getattr(getattr(e, "response", None), "status_code", None)
    if type(e).__name__ in ("GatedRepoError", "RepositoryNotFoundError") or status in (401, 403):
        return (f"Hugging Face refused {f.repo} — log in with hf auth login or accept the model's terms on "
                f"https://huggingface.co/{f.repo}")
    return f"download failed for {f.file}: {e}"


def _move_into_place(got: Path, dest: Path, name: str) -> None:
    """Move a staged file to dest/name; across disks, copy to a hidden .part file first. Never leaves a partial
    file under the final name."""
    try:
        os.replace(got, dest / name)
        return
    except OSError as e:
        if e.errno != errno.EXDEV:
            raise SetupError(f"can't write to {dest}: {e}") from e
    part = dest / f".{name}.part"
    try:
        shutil.copyfile(got, part)
        os.replace(part, dest / name)
        got.unlink(missing_ok=True)
    except OSError as e:
        part.unlink(missing_ok=True)
        raise SetupError(f"can't write to {dest}: {e}") from e


def download_models(templates: list[str], models_dir: Path, template_dirs: list[Path], *, log: Log = print,
                    download: Download | None = None,
                    disk_free: Callable[[Path], int] | None = None) -> list[ModelFile]:
    """Download the files these templates need that are not in `models_dir/<folder>/`. Each file is staged under
    `models_dir/.filmkit_downloads` and then moved into place, so a failure never leaves a partial file there."""
    models_dir = Path(models_dir)
    files = missing_files(wanted_files(templates, template_dirs), models_dir)
    if not files:
        log("all model files are present")
        return []
    unsourced = [f for f in files if not (f.repo and f.path)]
    if unsourced:
        f = unsourced[0]
        raise SetupError(f"no download source for {f.folder}/{f.file} — put it in {models_dir / f.folder} yourself")
    need = sum(f.bytes for f in files)
    try:
        models_dir.mkdir(parents=True, exist_ok=True)
        free = (disk_free or free_space)(models_dir)
    except OSError as e:
        raise SetupError(f"can't write to {models_dir}: {e}") from e
    if free < need + 2 * GIB:
        raise SetupError(f"needs {_gb(need)} GB plus 2 GB to spare; {_gb(free)} GB free in {models_dir}")
    download = download or (_fake_download if _fake() else _hf_download)
    staging = models_dir / STAGING
    for i, f in enumerate(files, 1):
        dest = models_dir / f.folder
        log(f"fetching {i}/{len(files)} {f.folder}/{f.file} ({_gb(f.bytes)} GB)")
        try:
            dest.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            raise SetupError(f"can't write to {dest}") from e
        if not os.access(dest, os.W_OK):
            raise SetupError(f"can't write to {dest}")
        try:
            got = download(f.repo, f.path, staging)
        except Exception as e:
            raise SetupError(_download_error(f, e)) from e
        _move_into_place(Path(got), dest, f.file)
        log(f"fetched {f.folder}/{f.file}")
    return files


# --- Stable Audio ----------------------------------------------------------------------------------------------

def _licence_lines(log: Log, dir_: Path) -> None:
    log(f"Stable Audio runtime ready in {dir_}")
    log(f"Accept the Stability AI Community License once, signed in to Hugging Face: {LICENCE_URL}")
    log("The first sound made downloads the model (about 3.3 GB) into the Hugging Face cache.")


def install_stable_audio(dir_: Path, *, log: Log = print, run: Run = _run, which: Which = shutil.which) -> None:
    dir_ = Path(dir_).expanduser()
    if _fake():
        exe = dir_ / ".venv" / "bin" / "stable-audio"
        _fake_stub(exe)
        log(f"cloning {REPO_URL} into {dir_} (fake)")
        _licence_lines(log, dir_)
        return
    if which("git") is None:
        raise SetupError("git is needed: https://git-scm.com/downloads")
    if which("uv") is None:
        raise SetupError("uv is needed: https://docs.astral.sh/uv/")
    if not (dir_ / ".git").is_dir():
        log(f"cloning {REPO_URL} into {dir_}")
        if run(["git", "clone", REPO_URL, str(dir_)]):
            raise SetupError(f"git clone failed — check your network, or remove {dir_} if it holds something else")
    run(["git", "-C", str(dir_), "fetch", "--quiet", "origin", COMMIT])      # may fail on a shallow mirror; fine
    if run(["git", "-C", str(dir_), "checkout", "--quiet", COMMIT]):
        raise SetupError(f"couldn't check out {COMMIT[:12]} in {dir_}")
    log("installing with uv sync (this takes a few minutes)")
    if run(["uv", "sync"], dir_):
        raise SetupError("uv sync failed — see the log above")
    _licence_lines(log, dir_)


# --- Qwen3 voice runtime ---------------------------------------------------------------------------------------

def install_voice_runtime(dir_: Path, *, log: Log = print, run: Run = _run, which: Which = shutil.which) -> None:
    dir_ = Path(dir_).expanduser()
    if _fake():
        exe = runtime_python(dir_)
        _fake_stub(exe)
        log(f"creating the voice runtime in {dir_} (fake)")
        _voice_ready_lines(log, dir_)
        return
    if which("uv") is None:
        raise SetupError("uv is needed: https://docs.astral.sh/uv/")
    dir_.mkdir(parents=True, exist_ok=True)
    log(f"creating the voice runtime in {dir_}")
    if run(["uv", "venv", "--python", "3.12", "--allow-existing", str(dir_ / ".venv")]):
        raise SetupError("uv venv failed — see the log above")
    py = str(runtime_python(dir_))
    if run(["uv", "pip", "install", "--python", py, "mlx-audio==0.5.8", "mlx-whisper==0.4.3",
            "soundfile==0.14.0"]):
        raise SetupError("installing mlx-audio / mlx-whisper failed — see the log above")
    log("downloading the voice models (about 10 GB) into the Hugging Face cache")
    if run([py, str(worker_path()), "--download"]):
        raise SetupError("downloading the voice models failed — check your network and run acs setup voice again")
    _voice_ready_lines(log, dir_)


def _voice_ready_lines(log: Log, dir_: Path) -> None:
    log(f"Voice runtime ready in {dir_}")
    log("Qwen3-TTS (Apache-2.0) speaks; Whisper (MIT) checks each take.")


# --- ffmpeg ----------------------------------------------------------------------------------------------------

def install_ffmpeg(*, log: Log = print, run: Run = _run, which: Which = shutil.which) -> None:
    if _fake():
        log("brew install ffmpeg (fake)")
        return
    if which("brew") is None:
        raise SetupError("Homebrew isn't installed — install ffmpeg from https://ffmpeg.org/download.html")
    log("brew install ffmpeg")
    if run(["brew", "install", "ffmpeg"]):
        raise SetupError("brew install ffmpeg failed — see the log above")
