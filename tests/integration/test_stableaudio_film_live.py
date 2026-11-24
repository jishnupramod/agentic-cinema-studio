import pytest
import yaml

from filmkit.audio.backend import FakeVoiceBackend
from filmkit.audio.sfx import StableAudioBackend
from filmkit.project import Project
from filmkit.sound import plan as sp
from filmkit.sound import takes as ft

pytestmark = pytest.mark.stableaudio


def test_one_film_effect_through_the_real_runtime(make_project):
    p = Project.load(make_project())
    (p.root / "sound.yaml").write_text(yaml.safe_dump({"effects": [
        {"id": "e01", "shot": "s01_sh01", "at": 0, "seconds": 2, "prompt": "a single wooden door knock"}]}))
    (o,) = ft.run_sound(p, StableAudioBackend("~/stable-audio-3", config_file="film.yaml"), FakeVoiceBackend(),
                        attempts_max=1)
    assert o.made == 1 and ft.cue_audio(p, sp.load_plan(p).cue("e01")).is_file()
