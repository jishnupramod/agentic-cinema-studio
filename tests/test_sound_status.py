import yaml

from filmkit.audio.backend import FakeVoiceBackend
from filmkit.audio.sfx import FakeSoundBackend
from filmkit.project import Project
from filmkit.sound import takes as ft
from filmkit.sound.status import sound_summary, summary_line


def test_absent_then_ready(make_project):
    p = Project.load(make_project())
    s = sound_summary(p)
    assert s.state == "absent" and s.next == "acs film sound plan"
    (p.root / "sound.yaml").write_text(yaml.safe_dump({"effects": [
        {"id": "e01", "shot": "s01_sh02", "video": "v001", "at": 0.2, "seconds": 2, "prompt": "door"}]}))
    s = sound_summary(p)
    assert (s.state, s.needs_takes, s.next) == ("ok", 1, "acs film sound make")
    ft.run_sound(p, FakeSoundBackend(), FakeVoiceBackend())
    s = sound_summary(p)
    assert (s.ready, s.needs_takes, s.next) == (1, 0, "acs film preview")


def test_unwatched_mistimed_and_line(make_project):
    p = Project.load(make_project())
    (p.root / "sound.yaml").write_text(yaml.safe_dump({"effects": [
        {"id": "e03", "shot": "s01_sh02", "video": "v001", "at": 0.2, "seconds": 2, "prompt": "door"}]}))
    p.update_shot("s01_sh02", lambda s: setattr(s.approved, "video", "v002"))
    s = sound_summary(p)
    assert s.unwatched == ["s01_sh02"] and s.mistimed == ["e03"] and s.next == "acs film sound plan"
    assert summary_line(s) == ("sound: 0 cues ready, 1 needs takes, 1 shot not yet watched, "
                               "1 effect mistimed (e03)")


def test_cues_with_only_failed_takes_need_you_not_takes(make_project):
    class Talky(FakeVoiceBackend):
        def transcribe(self, wav, language=None):
            return "hello there my friend"
    p = Project.load(make_project())
    (p.root / "sound.yaml").write_text(yaml.safe_dump({"effects": [
        {"id": "e01", "shot": "s01_sh02", "video": "v001", "at": 0.2, "seconds": 2, "prompt": "door"}]}))
    ft.run_sound(p, FakeSoundBackend(), Talky())
    s = sound_summary(p)
    assert (s.needs_you, s.needs_takes, s.ready, s.next) == (1, 0, 0, "acs film preview")


def test_corrupt_watched_file_is_broken_not_a_traceback(make_project):
    p = Project.load(make_project())
    (p.root / "sound").mkdir(exist_ok=True)
    (p.root / "sound" / "watched.yaml").write_text("[1, 2")
    s = sound_summary(p)
    assert s.state == "broken" and s.next == "fix sound.yaml"


def test_off_and_broken(make_project):
    p = Project.load(make_project())
    p.film.sound.enabled = False
    assert sound_summary(p).state == "off" and summary_line(sound_summary(p)) == "sound: off"
    p.film.sound.enabled = True
    (p.root / "sound.yaml").write_text("effects: [{id: e01}]")
    s = sound_summary(p)
    assert s.state == "broken" and s.next == "fix sound.yaml"
    assert summary_line(s) == "sound: sound.yaml has problems — fix sound.yaml"
