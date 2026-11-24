import subprocess
import wave

import pytest
import yaml

from filmkit.audio.backend import FakeVoiceBackend
from filmkit.audio.sfx import FakeSoundBackend
from filmkit.audio.takes import DialogueTake, dialogue_dir, write_dialogue_take
from filmkit.media import probe_video
from filmkit.preview import render_preview
from filmkit.project import Project
from filmkit.sound import takes as ft


def _line(root, shot_id, seconds=0.8):
    wav = dialogue_dir(root, shot_id) / "d001.wav"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                    f"sine=frequency=300:duration={seconds}", "-ar", "24000", "-ac", "1", str(wav)], check=True)
    write_dialogue_take(root, DialogueTake(take_id="d001", shot_id=shot_id, outcome="ok", file="d001.wav",
                                           speaker="mira", text="Look!", engine="omnivoice"))
    data = yaml.safe_load((root / "shots.yaml").read_text())
    for s in data:
        if s["id"] == shot_id:
            s.setdefault("approved", {})["dialogue"] = "d001"
            s.setdefault("dialogue", "MIRA: Look!")
    (root / "shots.yaml").write_text(yaml.safe_dump(data, sort_keys=False))


def _audio(path, out):
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(path), "-ac", "1", "-ar", "48000", str(out)],
                   check=True)
    with wave.open(str(out)) as w:
        import struct
        data = w.readframes(w.getnframes())
        return [abs(v) for v in struct.unpack(f"<{len(data) // 2}h", data)]


def _peak(samples, a, b, rate=48000):
    return max(samples[int(a * rate):int(b * rate)] or [0])


def test_preview_with_nothing_to_hear_is_silent_and_full_length(make_project, tmp_path):
    p = Project.load(make_project())
    p.film.sound.enabled = False
    r = render_preview(p)
    frames, fps = probe_video(r.video)
    assert r.video == p.root / "export/preview.mp4" and frames == 48 and fps == 16
    assert max(_audio(r.video, tmp_path / "a.wav")) < 10
    assert r.lines == 0 and r.sound_notes == ["sound is off in film.yaml"]
    assert not (p.root / "export/.preview-work").exists()


def test_dialogue_is_placed_at_its_shot(make_project, tmp_path):
    p = Project.load(make_project())
    _line(p.root, "s01_sh02")
    p = Project.load(p.root)
    p.film.sound.enabled = False
    r = render_preview(p)
    s = _audio(r.video, tmp_path / "a.wav")
    assert r.lines == 1
    assert _peak(s, 0.2, 0.8) < 30 and _peak(s, 1.15, 1.7) > 1000        # shot 2 starts at 1.0 s



def test_removed_line_plays_no_dialogue(make_project):
    from filmkit.preview import dialogue_clips
    from filmkit.timeline import build_film_timeline
    p = Project.load(make_project())
    _line(p.root, "s01_sh02")
    p = Project.load(p.root)
    assert len(dialogue_clips(p, build_film_timeline(p))) == 1
    p.update_shot("s01_sh02", lambda s: setattr(s, "dialogue", None))
    p = Project.load(p.root)
    assert p.shot("s01_sh02").approved.dialogue == "d001"
    assert dialogue_clips(p, build_film_timeline(p)) == []

def test_effect_lands_at_shot_start_plus_at_and_peaks_stay_under_the_ceiling(make_project, tmp_path):
    p = Project.load(make_project())
    (p.root / "sound.yaml").write_text(yaml.safe_dump({"effects": [
        {"id": "e01", "shot": "s02_sh01", "at": 0.5, "seconds": 1, "prompt": "door"}]}))
    ft.run_sound(p, FakeSoundBackend(tail_s=0.0), FakeVoiceBackend())
    r = render_preview(p)
    s = _audio(r.video, tmp_path / "a.wav")
    assert r.sound_left_out == [] and r.sound_notes == []
    assert _peak(s, 1.5, 2.4) < 50 and _peak(s, 2.6, 2.9) > 500         # shot 3 starts at 2.0 s; +0.5 s
    assert max(s) < 32767 * 10 ** (-1.5 / 20)


def test_sound_is_ducked_under_the_dialogue(make_project, monkeypatch):
    from filmkit import preview as pv
    seen = []
    real = pv.write_envelope
    monkeypatch.setattr(pv, "write_envelope", lambda path, windows, total, duck_db, *a: (
        seen.append((windows, total, duck_db)), real(path, windows, total, duck_db, *a))[1])
    p = Project.load(make_project())
    _line(p.root, "s01_sh02", seconds=0.8)
    (p.root / "sound.yaml").write_text(yaml.safe_dump({"ambience": [
        {"id": "a01", "first": "s01_sh01", "last": "s02_sh01", "prompt": "sea wind"}]}))
    p = Project.load(p.root)
    ft.run_sound(p, FakeSoundBackend(), FakeVoiceBackend())
    render_preview(p)
    ((windows, total, duck_db),) = seen
    assert duck_db == 6 and total == pytest.approx(3.0)
    (w,) = windows
    assert w[0] == pytest.approx(0.75) and w[1] == pytest.approx(2.15, abs=0.02)   # 1.0−0.25 … 1.8+0.35


def test_sound_notes_when_there_is_no_plan(make_project):
    p = Project.load(make_project())
    r = render_preview(p)
    assert r.sound_notes == ["no sound.yaml — run acs film sound plan"]


def test_real_clips_are_scaled_padded_and_cut_to_the_timeline(make_project):
    import json
    from filmkit.media import make_test_clip
    from filmkit.timeline import build_film_timeline
    from tests.conftest import approve_videos
    root = make_project()
    p = approve_videos(root)
    odd = p.take_file("s01_sh02", p.shot("s01_sh02").approved.video)
    make_test_clip(odd, frames=12, fps=24, width=200, height=200)
    p = Project.load(root)
    p.film.sound.enabled = False
    timeline = build_film_timeline(p)
    assert [s.length_f for s in timeline.spans if s.shot.id == "s01_sh02"] == [8]
    r = render_preview(p)
    frames, fps = probe_video(r.video)
    assert frames == timeline.total_f and fps == p.film.fps
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                          "stream=width,height", "-of", "json", str(r.video)],
                         capture_output=True, text=True, check=True).stdout
    st = json.loads(out)["streams"][0]
    assert (st["width"], st["height"]) == (p.film.width, p.film.height) == (320, 192)


def test_a_project_path_with_a_quote_still_previews(make_project):
    p = Project.load(make_project("it's a film"))
    r = render_preview(p)
    assert r.video.is_file()


def test_preview_mux_uses_the_chosen_aac_encoder_and_a_time_limit(make_project, monkeypatch):
    from filmkit import preview
    seen = []
    real = preview._ffmpeg

    def spy(args, **kw):
        if "-c:a" in args:
            seen.append((args, kw))
        return real(args)
    monkeypatch.setattr(preview, "_ffmpeg", spy)
    monkeypatch.setattr(preview, "aac_args", lambda: ["-c:a", "aac", "-b:a", "128k"])
    render_preview(Project.load(make_project()))
    (args, kw), = seen
    i = args.index("-c:a")
    assert args[i:i + 4] == ["-c:a", "aac", "-b:a", "128k"]
    assert kw["timeout"] >= preview.ENCODE_STALL_S
