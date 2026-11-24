import subprocess
from pathlib import Path

from filmkit.env import env_flag, env_value

ROOT = Path(__file__).resolve().parent.parent


def test_env_prefers_acs(monkeypatch):
    monkeypatch.setenv("ACS_FAKE_BRAIN", "1")
    monkeypatch.setenv("FILMKIT_FAKE_BRAIN", "0")
    assert env_flag("FAKE_BRAIN") is True


def test_env_falls_back_to_filmkit_then_storykit(monkeypatch):
    for p in ("ACS_", "FILMKIT_", "STORYKIT_"):
        monkeypatch.delenv(p + "FAKE_SOUND", raising=False)
    monkeypatch.setenv("STORYKIT_FAKE_SOUND", "1")
    assert env_flag("FAKE_SOUND")
    monkeypatch.setenv("FILMKIT_FAKE_SOUND", "0")
    assert not env_flag("FAKE_SOUND")
    assert env_value("NOPE_NOT_SET") is None


def test_no_raw_env_reads_left():
    out = subprocess.run(
        ["git", "grep", "-n", r"os.environ.*\(FILMKIT\|STORYKIT\)_", "--", "src"],
        cwd=ROOT, capture_output=True, text=True,
    ).stdout
    assert {line.split(":")[0] for line in out.splitlines()} <= {"src/filmkit/env.py"}
