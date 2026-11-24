import os
import pytest
from filmkit.backends import VideoJob
from filmkit.backends.comfy import ComfyBackend
from filmkit.comfy.client import ComfyClient
from filmkit.comfy.templates import BUILTIN_DIR
from filmkit.media import probe_video

pytestmark = pytest.mark.comfy
URL = os.environ.get("FILMKIT_COMFY_URL", "http://127.0.0.1:8188")


def test_text_to_video_end_to_end(tmp_path):
    backend = ComfyBackend(ComfyClient(URL, timeout_s=1800), [BUILTIN_DIR])
    assert [p.message for p in backend.check(["wan21_t2v_1_3b"])] == []
    files = backend.generate_video(VideoJob(
        prompt="flat 2D animation of a red paper boat drifting on a calm pond", negative="blurry",
        seed=42, width=480, height=320, frames=17, fps=16, start_image=None,
        template="wan21_t2v_1_3b", out_dir=tmp_path, stem="live"))
    frames, fps = probe_video(files[0])
    assert files[0].name == "live.mp4" and frames == 17 and abs(fps - 16) < 0.01
