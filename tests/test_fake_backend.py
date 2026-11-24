import pytest
from PIL import Image
from filmkit.backends import BackendError, ImageJob, TemplateInfo, VideoJob, snap_frames
from filmkit.backends.fake import FakeBackend
from filmkit.media import probe_video


def test_snap_frames():
    info = TemplateInfo(kind="video", frame_multiple=4, frame_offset=1, max_frames=81)
    assert snap_frames(64, info) == 65
    assert snap_frames(66, info) == 65
    assert snap_frames(67, info) == 69
    assert snap_frames(1, info) == 5
    assert snap_frames(500, info) == 81
    assert snap_frames(30, TemplateInfo(kind="video")) == 30


def test_fake_generates_image_and_video(tmp_path):
    b = FakeBackend()
    img = b.generate_image(ImageJob("p", "", 1, 320, 192, [], "fake_image", tmp_path, "k001"))
    assert img == [tmp_path / "k001.png"] and Image.open(img[0]).size == (320, 192)
    vid = b.generate_video(VideoJob("p", "", 1, 320, 192, 17, 16, img[0], "fake_video", tmp_path, "v001"))
    assert vid == [tmp_path / "v001.mp4"] and probe_video(vid[0])[0] == 17
    assert len(b.calls) == 2 and b.check(["fake_image"]) == []
    assert b.template_info("fake_image").max_refs == 3


@pytest.mark.parametrize("template,kind", [
    ("fake_image", "image"), ("fake_video", "video"),
    ("qwen_edit_2509_lightning", "image"),          # real default keyframe template: no "image" substring
    ("wan22_i2v_14b_lightning", "video"),            # real default video template: no "video" substring
    ("wan21_t2v_1_3b", "video"),
    ("wan22_ti2v_5b", "video"),
    ("wan22_flf_14b_lightning", "video"),
])
def test_fake_template_info_kind_matches_real_default_template_names(template, kind):
    assert FakeBackend().template_info(template).kind == kind


def test_fake_template_info_has_end_image_for_flf_templates_only():
    assert FakeBackend().template_info("wan22_flf_14b_lightning").has_end_image is True
    assert FakeBackend().template_info("wan22_i2v_14b_lightning").has_end_image is False


def test_fake_failure_injection(tmp_path):
    b = FakeBackend(fail_stems={"k001"})
    with pytest.raises(BackendError, match="injected failure"):
        b.generate_image(ImageJob("p", "", 1, 64, 64, [], "fake_image", tmp_path, "k001"))
