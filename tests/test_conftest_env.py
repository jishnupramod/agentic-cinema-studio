import os

from filmkit import doctor


def test_no_flags_leak_from_the_outer_environment():
    leaked = [k for k in os.environ if k.startswith(("FILMKIT_", "STORYKIT_"))
              or (k.startswith("ACS_") and k != "ACS_CONFIG_DIR")]
    assert leaked == []


def test_machine_runtimes_point_into_temp_folders():
    from tests.conftest import REAL_HOME
    home = REAL_HOME
    assert not os.path.expanduser(str(doctor.MACHINE_AUDIO.runtime)).startswith(home + "/qwen3-voice")
    assert not os.path.expanduser(str(doctor.MACHINE_SOUND_RUNTIME)).startswith(home + "/stable-audio-3")


def test_home_is_a_temp_folder():
    from pathlib import Path

    from tests.conftest import REAL_HOME
    assert REAL_HOME and Path.home() != Path(REAL_HOME) and os.path.expanduser("~") != REAL_HOME


def test_ci_variables_never_reach_the_clis():
    import os
    assert "GITHUB_ACTIONS" not in os.environ and "PY_COLORS" not in os.environ
    from rich.console import Console
    assert Console().width >= 200


def test_setup_never_reads_the_real_disk(tmp_path):
    from filmkit import setup
    assert setup.free_space(tmp_path) >= 10 ** 13      # the conftest's stand-in: plenty, whatever this disk has


def test_simulated_setup_never_reads_the_real_disk(tmp_path, monkeypatch):
    """The studio runs setup in a child process the conftest can't patch; ACS_FAKE_SETUP reaches it."""
    from tests.conftest import _REAL
    real = _REAL["free_space"]
    monkeypatch.setattr("shutil.disk_usage", lambda p: (_ for _ in ()).throw(AssertionError("read the real disk")))
    monkeypatch.setenv("ACS_FAKE_SETUP", "1")
    assert real(tmp_path) >= 10 ** 13
