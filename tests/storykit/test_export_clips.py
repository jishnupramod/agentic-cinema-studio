import pytest

from filmkit.media import probe_video
from storykit.export.clips import export_clips, export_sound
from storykit.models import Story
from storykit.music.prep import duration_of
from storykit.project import StoryProject
from storykit.sound import plan as sp
from storykit.render.encode import FramePipe, render_beat_clip
from storykit.timeline import build_timeline

from .test_encode import fake_story  # noqa: F401
from .test_sound_mix import _sounded


@pytest.fixture(autouse=True)
def tiny_output(monkeypatch):
    monkeypatch.setattr(Story, "output_size", lambda self: (72, 128))


def test_frame_pipe_video_only(tmp_path):
    from PIL import Image
    out = tmp_path / "v.mp4"
    with FramePipe(out, (64, 48), 10, None) as pipe:
        for _ in range(5):
            pipe.write(Image.new("RGB", (64, 48), (10, 20, 30)))
    assert probe_video(out)[0] == 5
    import subprocess
    streams = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type", "-of", "csv=p=0",
                              str(out)], capture_output=True, text=True).stdout.split()
    assert streams == ["video"]


def test_beat_clip_middle_has_both_handles(fake_story, tmp_path):  # noqa: F811
    p = fake_story()
    tl = build_timeline(p)
    cf = p.story.timing.crossfade_s
    pb = tl.beats[1]
    off, length = render_beat_clip(p, tl, 1, tmp_path / "b002.mp4", handle_s=cf / 2)
    frames, fps = probe_video(tmp_path / "b002.mp4")
    assert fps == 30 and frames == round(length * 30)
    assert abs(length - (pb.duration + cf)) <= 1 / 30 + 1e-9
    assert abs(off - cf / 2) <= 1 / 30 + 1e-9


def test_beat_clip_first_has_no_head_handle_and_last_no_tail(fake_story, tmp_path):  # noqa: F811
    p = fake_story()
    tl = build_timeline(p)
    cf = p.story.timing.crossfade_s
    off, length = render_beat_clip(p, tl, 0, tmp_path / "a.mp4", handle_s=cf / 2)
    assert off == 0 and abs(length - (tl.beats[0].duration + cf / 2)) <= 1 / 30 + 1e-9
    last = len(tl.beats) - 1
    off, length = render_beat_clip(p, tl, last, tmp_path / "z.mp4", handle_s=cf / 2)
    assert abs(off - cf / 2) <= 1 / 30 + 1e-9 and abs(length - (tl.beats[last].duration + cf / 2)) <= 1 / 30 + 1e-9
    assert probe_video(tmp_path / "z.mp4")[0] == round(length * 30)


def test_export_clips(fake_story, tmp_path):  # noqa: F811
    p = fake_story()
    tl = build_timeline(p)
    seen = []
    got = export_clips(p, tl, tmp_path / "clips", progress=lambda d, t: seen.append((d, t)))
    assert [c[0].name for c in got] == ["b001.mp4", "b002.mp4", "b003.mp4", "b004.mp4"]
    assert all(c[0].is_file() for c in got)
    assert seen[-1] == (4, 4)


def test_export_sound_writes_each_clip_to_its_own_file(voiced, tmp_path):
    p, plan = _sounded(voiced)
    tl = build_timeline(p, allow_missing=True)
    clips, missing = export_sound(p, tl, tmp_path / "sound")
    assert missing == [] and [(c.kind, c.cue) for c in clips] == [("ambience", "a01"), ("effect", "e01")]
    a, b = sp.ambience_window(tl, plan.ambience[0])
    assert clips[0].start == pytest.approx(a) and clips[1].start == pytest.approx(sp.effect_time(tl, plan.effects[0]))
    assert duration_of(tmp_path / "sound" / "a01.wav") == pytest.approx(b - a, abs=0.05)
    assert (tmp_path / "sound" / "e01.wav").is_file() and not (tmp_path / "sound" / ".work").exists()


def test_export_sound_without_a_plan(voiced, tmp_path):
    p = StoryProject.load(voiced)
    tl = build_timeline(p, allow_missing=True)
    assert export_sound(p, tl, tmp_path / "sound") == ([], ["sound.yaml"])
