"""Commit a re-storyboard so that a crash can't leave a story half-changed. The new state is staged in
`.reboard-<stamp>/` inside the story with a journal of steps (folder renames, `.prev` copies, file replacements,
storyboard.yaml last). Each step can be repeated and the journal records how far it got, so an interrupted commit
is finished by running the journal again. Callers hold the storyboard lock."""
from __future__ import annotations

import json
import os
import shutil
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal

from filmkit.project import atomic_write_text

from .project import StoryError

JOURNAL = "journal.json"
STAGE_PREFIX = ".reboard-"


@dataclass(frozen=True)
class Step:
    op: Literal["rename", "copy", "replace", "rmdir"]
    src: str              # relative to the story root
    dst: str = ""


def new_stage(root: Path, stamp: str) -> Path:
    root = Path(root)
    stage, n = root / f"{STAGE_PREFIX}{stamp}", 1
    while stage.exists():
        n += 1
        stage = root / f"{STAGE_PREFIX}{stamp}-{n}"
    stage.mkdir()
    return stage


def pending(root: Path) -> Path | None:
    """The staging folder of a commit that was interrupted, if one was left behind."""
    return next((d for d in sorted(Path(root).glob(f"{STAGE_PREFIX}*")) if (d / JOURNAL).is_file()), None)


def discard_unjournaled(root: Path) -> None:
    """Remove staging folders that never got a journal: a run that stopped while staging changed nothing."""
    for d in Path(root).glob(f"{STAGE_PREFIX}*"):
        if d.is_dir() and not (d / JOURNAL).is_file():
            shutil.rmtree(d, ignore_errors=True)


def write_journal(stage: Path, steps: list[Step]) -> None:
    atomic_write_text(Path(stage) / JOURNAL, json.dumps({"steps": [asdict(s) for s in steps], "done": 0}, indent=1))


def run_journal(root: Path, stage: Path) -> None:
    """Run the steps not yet done, recording progress after each, then remove the staging folder."""
    path = Path(stage) / JOURNAL
    data = json.loads(path.read_text(encoding="utf-8"))
    steps = [Step(**s) for s in data["steps"]]
    for k in range(int(data["done"]), len(steps)):
        _apply(Path(root), steps[k])
        data["done"] = k + 1
        atomic_write_text(path, json.dumps(data, indent=1))
    shutil.rmtree(stage)


def _apply(root: Path, step: Step) -> None:
    src, dst = root / step.src, root / step.dst
    if step.op == "rename":
        if not os.path.lexists(src):
            return                               # already moved before an interruption (or nothing to move)
        if os.path.lexists(dst):
            raise StoryError(f"cannot move {step.src} to {step.dst}: {step.dst} already exists")
        dst.parent.mkdir(parents=True, exist_ok=True)
        os.rename(src, dst)
    elif step.op == "copy":                      # keep a .prev copy of a file about to be replaced
        if src.is_file():
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
    elif step.op == "replace":                   # src is a staged file
        if src.is_file():
            dst.parent.mkdir(parents=True, exist_ok=True)
            os.replace(src, dst)
    elif src.is_dir() and not any(src.iterdir()):    # rmdir: an emptied temporary folder
        src.rmdir()


def link_tree(src: Path, dst: Path) -> None:
    """Copy a folder by hard-linking its files, falling back to a real copy where a link isn't possible."""
    def link(s: str, d: str) -> None:
        try:
            os.link(s, d)
        except OSError:
            shutil.copy2(s, d)
    shutil.copytree(src, dst, copy_function=link)
