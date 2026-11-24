"""The package declares Python >= 3.11, so every source file must compile under 3.11 (no
3.12-only syntax such as same-quote nested f-strings). Skipped when no 3.11 is installed."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

SRC_ROOT = Path(__file__).resolve().parents[1] / "src"
SRC_DIRS = [SRC_ROOT / "filmkit", SRC_ROOT / "storykit"]

# Compiles in memory, so no 3.11 bytecode is written into the source tree.
_COMPILE_ALL = """
import pathlib, sys
failed = []
for path in sorted(p for d in sys.argv[1:] for p in pathlib.Path(d).rglob("*.py")):
    try:
        compile(path.read_text(encoding="utf-8"), str(path), "exec")
    except SyntaxError as e:
        failed.append(f"{path}:{e.lineno}: {e.msg}")
print("\\n".join(failed))
sys.exit(1 if failed else 0)
"""


def _python311() -> str | None:
    found = shutil.which("python3.11")
    if found:
        return found
    uv = shutil.which("uv")
    if uv is None:
        return None
    from tests.conftest import REAL_HOME          # uv keeps its Pythons under the real home; tests run in a temp one
    r = subprocess.run([uv, "python", "find", "3.11"], capture_output=True, text=True,
                       env={**os.environ, "HOME": REAL_HOME})
    path = r.stdout.strip()
    return path if r.returncode == 0 and path else None


def test_every_source_file_compiles_under_python_3_11():
    python = _python311()
    if python is None:
        pytest.skip("no Python 3.11 interpreter found")
    r = subprocess.run([python, "-c", _COMPILE_ALL, *map(str, SRC_DIRS)], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
