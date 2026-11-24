import pytest

from filmkit.backends.fake import FakeBackend
from filmkit.media import make_test_clip
from filmkit.pipeline import run_keyframes, run_videos
from filmkit.project import Project
from filmkit.state import approve
from filmkit.timeline import build_film_timeline


def _two_clips(make_project):
    p, b = Project.load(make_project()), FakeBackend()
    q = lambda *a: None
    run_keyframes(p, b, log=q)
    approve(p, "s01_sh01", "k001"); approve(p, "s01_sh02", "k001")
    run_videos(p, b, log=q)
    approve(p, "s01_sh01", "v001"); approve(p, "s01_sh02", "v001")
    return p


def test_frames_match_the_fcpxml(make_project):
    tl = build_film_timeline(_two_clips(make_project))
    assert [(s.shot.id, s.start_f, s.length_f) for s in tl.spans] == [
        ("s01_sh01", 0, 17), ("s01_sh02", 17, 17), ("s02_sh01", 34, 16)]
    assert tl.total_f == 50 and tl.total == pytest.approx(50 / 16)
    assert tl.spans[0].video is not None and tl.spans[2].video is None
    assert tl.span("s01_sh02").start == pytest.approx(17 / 16) and tl.index("s02_sh01") == 2
    assert tl.span("nope") is None


def test_clip_fps_differs_from_film_fps(make_project):
    p = _two_clips(make_project)
    clip = p.take_file("s01_sh01", "v001")
    make_test_clip(clip, frames=48, fps=24, width=320, height=192)     # 2 s at 24 fps
    tl = build_film_timeline(Project.load(p.root))
    assert tl.spans[0].length_f == 32                                     # round(48 * 16 / 24)
