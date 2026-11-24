"""The release wheel installs with uv under its own name (opt-in: pytest -m release; it builds the wheel and resolves
every dependency into an empty cache, so it needs the network and a few minutes)."""
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
WHEEL_NAME = re.compile(r"^agentic_cinema_studio-\d+(\.\d+)*-py3-none-any\.whl$")


@pytest.mark.release
def test_release_wheel_installs_as_a_uv_tool(tmp_path):
    uv = shutil.which("uv")
    assert uv, "needs uv"
    out = tmp_path / "dist"
    from tests.conftest import REAL_HOME          # uv's own cache and Pythons, not the tests' temp home
    subprocess.run([uv, "build", "--wheel", "--out-dir", str(out)], cwd=ROOT, check=True, capture_output=True,
                   env={**os.environ, "HOME": REAL_HOME})
    wheels = list(out.glob("*.whl"))
    assert len(wheels) == 1 and WHEEL_NAME.match(wheels[0].name), wheels
    env = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp_path / "home"),
           "UV_TOOL_DIR": str(tmp_path / "tools"), "UV_TOOL_BIN_DIR": str(tmp_path / "bin"),
           "UV_CACHE_DIR": str(tmp_path / "cache"), "UV_PYTHON_INSTALL_DIR": str(tmp_path / "python")}
    (tmp_path / "home").mkdir()
    r = subprocess.run([uv, "tool", "install", "--force", str(wheels[0])], env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    help_ = subprocess.run([str(tmp_path / "bin" / "acs"), "--help"], env=env, capture_output=True, text=True)
    assert help_.returncode == 0 and "Agentic Cinema Studio" in help_.stdout, help_.stdout + help_.stderr
