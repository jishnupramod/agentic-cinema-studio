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
