from pathlib import Path

import pytest
from filmkit.backends import BackendError
from filmkit.comfy.client import ComfyError
from filmkit.comfy.templates import BUILTIN_DIR
from filmkit.media import probe_audio
from storykit.music.backend import INSTRUMENTAL, ComfyMusicBackend, FakeMusicBackend, MusicJob

T = "ace_step_15_turbo"


class Stub:
    def __init__(self, fail=False, info=None):
        self.fail, self.info, self.runs = fail, info, []

    def run(self, workflow, out_dir, stem):
        if self.fail:
            raise ComfyError("boom")
        self.runs.append((workflow, out_dir, stem))
        return [Path(out_dir) / f"{stem}.flac"]

    def object_info(self):
        if isinstance(self.info, Exception):
            raise self.info
        return self.info


def job(tmp_path, tags="warm piano"):
    return MusicJob(tags=tags, bpm=80, key="D minor", seconds=30.0, seed=5, out_dir=tmp_path, stem="c1")


def test_generate_fills_workflow(tmp_path):
    c = Stub()
    p = ComfyMusicBackend(c, [BUILTIN_DIR]).generate(job(tmp_path), T)
    assert p == tmp_path / "c1.flac"
    wf, out_dir, stem = c.runs[0]
    n5 = wf["5"]["inputs"]
    assert n5["tags"] == f"warm piano, {INSTRUMENTAL}" and n5["lyrics"] == "[instrumental]"
    assert (n5["bpm"], n5["keyscale"], n5["duration"], n5["seed"]) == (80, "D minor", 30.0, 5)
    assert wf["7"]["inputs"]["seconds"] == 30.0 and wf["8"]["inputs"]["seed"] == 5
    assert (out_dir, stem) == (tmp_path, "c1")


def test_instrumental_suffix_added_once(tmp_path):
    c = Stub()
    ComfyMusicBackend(c, [BUILTIN_DIR]).generate(job(tmp_path, "Instrumental strings"), T)
    assert c.runs[0][0]["5"]["inputs"]["tags"] == "Instrumental strings"


def test_generate_comfy_error_is_backend_error(tmp_path):
    with pytest.raises(BackendError):
        ComfyMusicBackend(Stub(fail=True), [BUILTIN_DIR]).generate(job(tmp_path), T)


def test_check_messages():
    info = {"UNETLoader": {"input": {"required": {"unet_name": [["other.safetensors"]]}}}}
    probs = ComfyMusicBackend(Stub(info=info), [BUILTIN_DIR]).check(T)
    assert any("needs node 'SaveAudio'" in p for p in probs)
    msg = next(p for p in probs if "needs model file 'acestep_v1.5_turbo.safetensors'" in p)
    assert "download it on Setup or run acs setup models" in msg and "`music: {enabled: false}` in story.yaml" in msg
    assert ComfyMusicBackend(Stub(info=ComfyError("down")), [BUILTIN_DIR]).check(T) == ["down"]
    assert "not found" in ComfyMusicBackend(Stub(info={}), [BUILTIN_DIR]).check("nope")[0]


def test_fake_backend_tone_then_silence(tmp_path):
    fb = FakeMusicBackend()
    j = job(tmp_path)
    p = fb.generate(j, T)
    assert p == tmp_path / "c1.wav" and fb.jobs == [j]
    assert abs(probe_audio(p) - 30.0) < 0.1
    import wave
    import struct
    with wave.open(str(p)) as w:
        assert (w.getframerate(), w.getnchannels()) == (48000, 2)
        w.setpos(10 * 48000)
        loud = max(abs(x) for x in struct.unpack("<200h", w.readframes(100)))
        w.setpos(28 * 48000)
        quiet = max(abs(x) for x in struct.unpack("<200h", w.readframes(100)))
    assert loud > 1000 and quiet == 0


def test_fake_backend_fail_stems(tmp_path):
    with pytest.raises(BackendError):
        FakeMusicBackend({"c1"}).generate(job(tmp_path), T)
