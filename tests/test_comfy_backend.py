import json
from pathlib import Path
import pytest
import yaml
from filmkit.backends import BackendError, ImageJob, VideoJob
from filmkit.backends.comfy import ComfyBackend
from filmkit.comfy.client import ComfyError

WF = {"11": {"class_type": "LoadImage", "inputs": {"image": ""}},
      "12": {"class_type": "LoadImage", "inputs": {"image": ""}},
      "20": {"class_type": "Enc", "inputs": {"prompt": "", "image1": ["11", 0], "image2": ["12", 0]}},
      "30": {"class_type": "Lat", "inputs": {"width": 0, "height": 0, "length": 0}},
      "40": {"class_type": "KSampler", "inputs": {"seed": 0}},
      "50": {"class_type": "Save", "inputs": {"filename_prefix": "", "fps": 0}},
      "60": {"class_type": "LoadImage", "inputs": {"image": ""}},
      "70": {"class_type": "LoadImage", "inputs": {"image": ""}}}
MAN = {"kind": "image", "workflow": "t.json", "ref_nodes": ["11", "12"],
       "slots": {"prompt": [["20", "prompt"]], "seed": [["40", "seed"]], "width": [["30", "width"]],
                 "height": [["30", "height"]], "frames": [["30", "length"]], "fps": [["50", "fps"]],
                 "start_image": [["60", "image"]], "filename_prefix": [["50", "filename_prefix"]]},
       "requires": {"nodes": ["Enc", "GGUFLoader"], "models": [
           {"node": "GGUFLoader", "input": "unet_name", "file": "m.gguf", "folder": "diffusion_models"}]}}
MAN_FLF = {**MAN, "slots": {**MAN["slots"], "end_image": [["70", "image"]]}}


class StubClient:
    def __init__(self, info=None, fail=None):
        self.info, self.fail, self.ran, self.uploads = info or {}, fail, [], []
    def object_info(self):
        if self.fail: raise ComfyError(self.fail)
        return self.info
    def upload_image(self, path):
        self.uploads.append(Path(path).name); return f"up_{Path(path).name}"
    def run(self, workflow, out_dir, stem):
        if self.fail: raise ComfyError(self.fail)
        self.ran.append(workflow); return [Path(out_dir) / f"{stem}.png"]


@pytest.fixture
def tdir(tmp_path):
    (tmp_path / "t.json").write_text(json.dumps(WF))
    (tmp_path / "t.manifest.yaml").write_text(yaml.safe_dump(MAN))
    return tmp_path


@pytest.fixture
def tdir_flf(tmp_path):
    (tmp_path / "t.json").write_text(json.dumps(WF))
    (tmp_path / "t.manifest.yaml").write_text(yaml.safe_dump(MAN_FLF))
    return tmp_path


def test_generate_image_uploads_refs_and_fills(tdir, tmp_path):
    c = StubClient()
    out = ComfyBackend(c, [tdir]).generate_image(
        ImageJob("a cat", "", 5, 640, 384, [tmp_path / "r1.png"], "t", tmp_path / "o", "k001"))
    wf = c.ran[0]
    assert out == [tmp_path / "o/k001.png"] and c.uploads == ["r1.png"]
    assert wf["20"]["inputs"] == {"prompt": "a cat", "image1": ["11", 0]} and "12" not in wf
    assert wf["11"]["inputs"]["image"] == "up_r1.png"
    assert (wf["30"]["inputs"]["width"], wf["40"]["inputs"]["seed"]) == (640, 5)
    assert wf["50"]["inputs"]["filename_prefix"] == "filmkit/k001"


def test_generate_video_sets_start_image_frames_fps(tdir, tmp_path):
    c = StubClient()
    ComfyBackend(c, [tdir]).generate_video(
        VideoJob("walk", "", 1, 832, 480, 65, 16, tmp_path / "kf.png", "t", tmp_path, "v001"))
    wf = c.ran[0]
    assert wf["60"]["inputs"]["image"] == "up_kf.png"
    assert (wf["30"]["inputs"]["length"], wf["50"]["inputs"]["fps"]) == (65, 16)


def test_generate_video_uploads_and_sets_end_image_when_given(tdir_flf, tmp_path):
    c = StubClient()
    ComfyBackend(c, [tdir_flf]).generate_video(
        VideoJob("walk", "", 1, 832, 480, 65, 16, tmp_path / "kf.png", "t", tmp_path, "v001",
                 end_image=tmp_path / "end.png"))
    wf = c.ran[0]
    assert wf["60"]["inputs"]["image"] == "up_kf.png"
    assert wf["70"]["inputs"]["image"] == "up_end.png"
    assert sorted(c.uploads) == ["end.png", "kf.png"]


def test_generate_video_leaves_end_image_absent_when_not_given(tdir_flf, tmp_path):
    c = StubClient()
    ComfyBackend(c, [tdir_flf]).generate_video(
        VideoJob("walk", "", 1, 832, 480, 65, 16, tmp_path / "kf.png", "t", tmp_path, "v001"))
    wf = c.ran[0]
    assert wf["70"]["inputs"]["image"] == ""
    assert c.uploads == ["kf.png"]


def test_generate_video_end_image_upload_error_becomes_backend_error(tdir_flf, tmp_path):
    class FlakyUploadClient(StubClient):
        def upload_image(self, path):
            if Path(path).name == "end.png":
                raise ComfyError("upload failed")
            return super().upload_image(path)

    with pytest.raises(BackendError, match="upload failed"):
        ComfyBackend(FlakyUploadClient(), [tdir_flf]).generate_video(
            VideoJob("walk", "", 1, 832, 480, 65, 16, tmp_path / "kf.png", "t", tmp_path, "v001",
                     end_image=tmp_path / "end.png"))


def test_errors_become_backend_errors(tdir, tmp_path):
    with pytest.raises(BackendError, match="MPS out of memory"):
        ComfyBackend(StubClient(fail="MPS out of memory"), [tdir]).generate_image(
            ImageJob("p", "", 1, 64, 64, [], "t", tmp_path, "k001"))


def test_check_reports_missing_node_model_template_and_unreachable(tdir):
    info = {"Enc": {}, "GGUFLoader": {"input": {"required": {"unet_name": [["other.gguf"]]}}}}
    msgs = [p.message for p in ComfyBackend(StubClient(info), [tdir]).check(["t", "absent"])]
    assert any("m.gguf" in m and "models/diffusion_models" in m for m in msgs)
    assert any("'absent' not found" in m for m in msgs)
    msgs = [p.message for p in ComfyBackend(StubClient({"Enc": {}}), [tdir]).check(["t"])]
    assert any("GGUFLoader" in m and "custom node" in m for m in msgs)
    msgs = [p.message for p in ComfyBackend(StubClient(fail="not reachable at http://x"), [tdir]).check(["t"])]
    assert msgs == ["not reachable at http://x"]
    ok = {"Enc": {}, "GGUFLoader": {"input": {"required": {"unet_name": [["m.gguf"]]}}}}
    assert ComfyBackend(StubClient(ok), [tdir]).check(["t"]) == []
