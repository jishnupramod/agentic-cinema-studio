import pytest
import yaml
from PIL import Image
from filmkit.backends.fake import FakeBackend
from filmkit.bench import run_bench, write_report, validate_config, BenchConfigError


def _config(tmp_path, configs):
    (tmp_path / "refs").mkdir()
    Image.new("RGB", (32, 32), "blue").save(tmp_path / "refs/a.png")
    path = tmp_path / "bench.yaml"
    path.write_text(yaml.safe_dump({"prompt": "p", "motion": "m", "negative": "n", "refs": ["refs/a.png"],
                                    "ceiling_minutes": 30, "configs": configs}))
    return path


def test_runs_configs_chains_start_image_and_reports(tmp_path):
    cfg = _config(tmp_path, [
        {"name": "kf", "kind": "image", "template": "fake_image", "width": 320, "height": 192},
        {"name": "vid", "kind": "video", "template": "fake_video", "width": 320, "height": 192,
         "seconds": 1, "fps": 16, "start_image": "kf"}])
    b = FakeBackend()
    mem = iter([3.0, 9.5, 4.0] * 50)
    results = run_bench(cfg, b, mem_probe=lambda: next(mem), log=lambda *a: None)
    assert [(r.name, r.ok) for r in results] == [("kf", True), ("vid", True)]
    assert results[1].frames == 17 and b.calls[1].start_image == tmp_path / "out/kf/kf.png"
    assert (tmp_path / "out/vid/vid.mp4").exists() and results[0].peak_mem_gb is not None
    report = tmp_path / "report.md"
    write_report(results, report, ceiling_minutes=30)
    text = report.read_text()
    assert "| kf |" in text and "| vid |" in text and "Fastest usable video config: **vid**" in text


def test_failures_are_recorded_and_dependents_skipped(tmp_path):
    cfg = _config(tmp_path, [
        {"name": "kf", "kind": "image", "template": "fake_image", "width": 64, "height": 64},
        {"name": "vid", "kind": "video", "template": "fake_video", "width": 64, "height": 64,
         "seconds": 1, "fps": 16, "start_image": "kf"}])
    results = run_bench(cfg, FakeBackend(fail_stems={"kf"}), log=lambda *a: None)
    assert [r.ok for r in results] == [False, False]
    assert "injected failure" in results[0].error and "start image config 'kf' failed" in results[1].error
    report = tmp_path / "report.md"
    write_report(results, report, ceiling_minutes=30)
    assert "No local video configuration succeeded" in report.read_text()


def test_verdict_omits_video_message_when_no_video_configs_were_run(tmp_path):
    from filmkit.bench import BenchResult
    image_only = BenchResult("kf", "image", "t", 320, 192, None, True, 54.0, 31.3, "out/kf/kf.png", None)
    report = tmp_path / "r.md"
    write_report([image_only], report, ceiling_minutes=30)
    text = report.read_text()
    assert "No local video configuration succeeded" not in text
    assert "Fastest keyframe config" in text


def test_verdict_flags_configs_over_the_ceiling(tmp_path):
    from filmkit.bench import BenchResult
    slow = BenchResult("slow", "video", "t", 832, 480, 97, True, 45 * 60.0, 20.0, "out/slow/slow.mp4", None)
    report = tmp_path / "r.md"
    write_report([slow], report, ceiling_minutes=30)
    assert "exceeds the 30-minute ceiling" in report.read_text()


def test_config_validation_catches_errors_before_running(tmp_path):
    bad_cfg = _config(tmp_path, [
        {"name": "kf", "kind": "image", "template": "fake_image", "wdith": 320, "height": 192},  # misspelled wdith
        {"name": "vid", "kind": "video", "template": "fake_video", "width": 320, "height": 192,
         "seconds": 1, "fps": None},  # fps is None
        {"name": "bad", "kind": "vdeo", "template": "fake_video", "width": 320, "height": 192,
         "seconds": 1, "fps": 16},  # bad kind
        {"name": "kf", "kind": "image", "template": "fake_image", "width": 100, "height": 100}])  # duplicate name
    b = FakeBackend()
    try:
        run_bench(bad_cfg, b, log=lambda *a: None)
        assert False, "should raise BenchConfigError"
    except BenchConfigError as e:
        msg = str(e)
        assert "missing key 'width'" in msg  # config kf, misspelled wdith
        assert "missing key 'fps'" in msg  # config vid, fps is None
        assert "kind must be 'image' or 'video'" in msg  # config bad, bad kind
        assert "duplicate config name 'kf'" in msg  # duplicate name
    assert len(b.calls) == 0, "no jobs should have run"


def test_report_is_written_after_each_config_not_only_at_the_end(tmp_path):
    cfg_path = _config(tmp_path, [
        {"name": "kf", "kind": "image", "template": "fake_image", "width": 64, "height": 64},
        {"name": "vid", "kind": "video", "template": "fake_video", "width": 64, "height": 64,
         "seconds": 1, "fps": 16, "start_image": "kf"}])

    class Interrupts(FakeBackend):
        def generate_video(self, job):
            raise KeyboardInterrupt()

    report = tmp_path / "report.md"
    with pytest.raises(KeyboardInterrupt):
        run_bench(cfg_path, Interrupts(), log=lambda *a: None, report_path=report, ceiling_minutes=30)
    assert report.exists(), "report.md should already have the first config's result"
    text = report.read_text()
    assert "| kf |" in text
    assert "| vid |" not in text   # the second config never finished (Ctrl-C)


def test_validate_config_tolerates_a_non_dict_config(tmp_path):
    assert validate_config(None) != []
    assert validate_config([1, 2, 3]) != []
    assert validate_config("nope") != []


def test_validate_config_accepts_valid_config(tmp_path):
    cfg = _config(tmp_path, [
        {"name": "kf", "kind": "image", "template": "fake_image", "width": 320, "height": 192},
        {"name": "vid", "kind": "video", "template": "fake_video", "width": 320, "height": 192,
         "seconds": 1, "fps": 16, "start_image": "kf"}])
    config_dict = yaml.safe_load(cfg.read_text())
    problems = validate_config(config_dict)
    assert problems == []
