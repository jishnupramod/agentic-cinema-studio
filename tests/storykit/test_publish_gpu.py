from pathlib import Path

import yaml
from PIL import Image

from filmkit.backends.fake import FakeBackend
from filmkit.comfy.templates import load_template
from storykit.brain.thumbs import FakeThumbChecker
from storykit.models import Beat, Line
from storykit.project import sha256_file
from storykit.publish import gpu

from .conftest import png

WORKFLOWS = Path(__file__).resolve().parents[2] / "src" / "filmkit" / "workflows"


def test_upscale_template_loads_with_one_ref():
    t = load_template("realesrgan_x2", [WORKFLOWS])
    assert t.ref_nodes == ["1"] and "ImageUpscaleWithModel" in t.requires_nodes
    manifest = yaml.safe_load((WORKFLOWS / "realesrgan_x2.manifest.yaml").read_text())
    assert manifest["requires"]["models"][0]["file"] == "RealESRGAN_x2.pth"


def test_upscaled_is_cached(make_story):
    p = make_story()
    pic = png(p.root / "pic.png", (64, 36))
    backend = FakeBackend()
    a = gpu.upscaled(p, backend, pic)
    b = gpu.upscaled(p, backend, pic)
    assert a == b and a.is_file() and a.parent == gpu.work_dir(p) / "upscaled"
    assert len(backend.calls) == 1 and backend.calls[0].template == "realesrgan_x2"
    assert backend.calls[0].refs == [pic]


def test_reframe_writes_a_take(make_story):
    p = make_story(style="ink")
    pic = png(p.root / "pic.png", (64, 36))
    beat = Beat(id="b002", kind="image", units=["u001"], picture="A fort on a hill",
                lines=[Line(speaker="narrator", text="x")])
    backend = FakeBackend()
    take, path = gpu.reframe(p, backend, beat, pic, "cover", "left")
    assert take == "f001" and path == gpu.frame_path(p, "f001") and path.is_file()
    job = backend.calls[0]
    assert (job.width, job.height) == (p.story.images.short_side, p.story.images.long_side)
    assert job.template == p.story.images.template and job.refs == [pic]
    assert "A fort on a hill" in job.prompt and "lower part" in job.prompt
    take2, _ = gpu.reframe(p, backend, beat, pic, "thumbnail", "right")
    assert take2 == "f002" and "right part" in backend.calls[1].prompt
    assert backend.calls[1].seed != job.seed
    recs = p.records(gpu.frames_dir(p), gpu.FrameTake)
    assert [(r.take_id, r.shape, r.side) for r in recs] == [("f001", "cover", "left"), ("f002", "thumbnail", "right")]
    assert recs[0].source_sha == sha256_file(pic) == gpu.frame_source(p, "f001")
    assert gpu.frame_source(p, "f009") is None


def test_fake_checker_weak_once_and_always(tmp_path):
    img = tmp_path / "a.jpg"
    Image.new("RGB", (8, 8)).save(img)
    c = FakeThumbChecker(weak={"cover-2"}, weak_once={"thumbnail-1"})
    first = c.check(None, [("thumbnail-1", img, "Two words"), ("cover-2", img, "Two words")])
    assert first["thumbnail-1"].verdict == "weak" and first["cover-2"].verdict == "weak"
    second = c.check(None, [("thumbnail-1", img, "Two words"), ("cover-2", img, "Two words")])
    assert second["thumbnail-1"].verdict == "pass" and second["cover-2"].verdict == "weak"
    assert c.calls == [["thumbnail-1", "cover-2"], ["thumbnail-1", "cover-2"]]
