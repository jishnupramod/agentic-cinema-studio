import yaml
from PIL import Image
from typer.testing import CliRunner
from filmkit.audio.takes import DialogueTake, write_dialogue_take
from filmkit.audio.voices import VoiceSpec, reference_path, save_voice, voice_hash
from filmkit.brain import read_review
from filmkit.brain.claude import ClaudeBrain
from filmkit.brain.runner import ClaudeRunner, RunnerStats
from filmkit.breakdown.fake import FakeDrafter
from filmkit.brain.breakdown import ClaudeDrafter
from filmkit.cli import _brain_usage_line, app, make_brain, make_drafter
from filmkit.models import Status
from filmkit.project import Project, load_film

_DIALOGUE_LINE = "It will reach the sea."


def _setup_dialogue(root, verdict="pass", duration=2.13):
    shots = yaml.safe_load((root / "shots.yaml").read_text())
    for s in shots:
        if s["id"] == "s01_sh01":
            s["dialogue"] = f"MIRA: {_DIALOGUE_LINE}"
    (root / "shots.yaml").write_text(yaml.safe_dump(shots, sort_keys=False))
    save_voice(root, "mira", VoiceSpec(instruct="female, young", seed=7,
                                        ref_text="Hello there.", approved="a001"))
    path = reference_path(root, "mira")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"reference-audio")
    write_dialogue_take(root, DialogueTake(
        take_id="d001", shot_id="s01_sh01", outcome="ok", speaker="mira", text=_DIALOGUE_LINE,
        engine="omnivoice", voice_hash=voice_hash(root, "mira"), file="d001.wav",
        duration=duration, verdict=verdict))

runner = CliRunner()


def run(*args, env=None, **kw):
    e = {"FILMKIT_FAKE": "1"}
    if env:
        e.update(env)
    return runner.invoke(app, [str(a) for a in args], env=e, **kw)


_BREAKDOWN_SCRIPT = """# Demo

INT. HOME - DAY

Hero opens the front door and looks up at the sky.

Friend runs up and hands Hero a folded map.
"""


def test_end_to_end_cli(tmp_path):
    film = tmp_path / "demo"
    assert run("init", film, "--title", "Demo").exit_code == 0
    assert run("init", film).exit_code == 2                      # refuses to overwrite

    r = run("validate", "-p", film)                                # scaffold has no ref images yet
    assert r.exit_code == 2 and "has no reference images" in r.output
    for cid in ("hero", "friend"):
        Image.new("RGB", (64, 64), "red").save(film / f"bible/characters/{cid}/refs/a_sheet.png")
    assert run("validate", "-p", film).exit_code == 0

    r = run("keyframes", "-p", film, "--takes", "2", "--seed", "1")
    assert r.exit_code == 0 and "s01_sh01/k002" in r.output and "skipped" in r.output
    assert run("approve", "-p", film, "s01_sh01", "k002").exit_code == 0
    assert run("approve", "-p", film, "s01_sh02", "k001").exit_code == 0
    assert run("approve", "-p", film, "s01_sh01", "k009").exit_code == 2

    assert run("videos", "-p", film).exit_code == 0
    assert run("approve", "-p", film, "s01_sh01", "v001").exit_code == 0

    r = run("status", "-p", film)
    assert r.exit_code == 0 and "s01_sh01" in r.output and "approved" in r.output and "k002" in r.output

    r = run("export", "-p", film)
    assert r.exit_code == 0
    assert (film / "export/timeline.fcpxml").exists() and (film / "export/contact_sheet.png").exists()


def test_init_scaffolds_end_frame_template(tmp_path):
    film = tmp_path / "demo"
    assert run("init", film, "--title", "Demo").exit_code == 0
    data = yaml.safe_load((film / "film.yaml").read_text())
    assert data["end_frame_template"] == "wan22_flf_14b_lightning"


def test_init_scaffolds_brain_config(tmp_path):
    film = tmp_path / "demo"
    assert run("init", film, "--title", "Demo").exit_code == 0
    data = yaml.safe_load((film / "film.yaml").read_text())
    assert data["brain"]["video_takes"] == 2
    assert data["brain"]["keyframe_takes"] == 4
    assert data["brain"]["model"] == "sonnet"
    assert data["brain"]["frames_per_clip"] == 10
    assert data["brain"]["image_px"] == 768
    assert data["brain"]["max_retry_minutes"] == 120
    assert data["brain"]["min_duration_s"] == 2
    assert data["brain"]["call_timeout_s"] == 300


def test_init_scaffolds_breakdown_config(tmp_path):
    film = tmp_path / "demo"
    assert run("init", film, "--title", "Demo").exit_code == 0
    data = yaml.safe_load((film / "film.yaml").read_text())
    assert data["breakdown"]["mode"] == "auto"
    assert data["breakdown"]["pace"] == "normal"
    assert data["breakdown"]["min_shot_s"] == 2
    assert data["breakdown"]["max_shot_s"] == 4
    assert data["breakdown"]["agent_max_turns"] == 40
    assert data["breakdown"]["agent_budget_usd"] == 2.0
    assert data["breakdown"]["render_minutes"]["keyframe"] == 1.2
    assert data["breakdown"]["render_minutes"]["video"] == {2: 6.5, 3: 12, 4: 23}
    assert list(data["breakdown"]["render_minutes"]["video"])[0] == 2


def test_init_scaffolds_audio_config(tmp_path):
    film = tmp_path / "demo"
    assert run("init", film, "--title", "Demo").exit_code == 0
    data = yaml.safe_load((film / "film.yaml").read_text())
    assert data["audio"] == {
        "url": "http://127.0.0.1:3900",
        "runtime": "~/qwen3-voice",
        "engine": "qwen3",
        "language": "auto",
        "effect_preset": "raw",
        "takes_per_line": 3,
        "candidates": 4,
        "max_wer": 0.15,
        "max_speedup": 1.15,
        "tail_s": 0.3,
        "timeout_s": 300,
    }


def test_init_blank_scaffolds_audio_config(tmp_path):
    film = tmp_path / "demo"
    assert run("init", film, "--title", "Demo", "--blank").exit_code == 0
    data = yaml.safe_load((film / "film.yaml").read_text())
    assert data["audio"]["engine"] == "qwen3"
    assert data["audio"]["takes_per_line"] == 3


def test_init_plain_unchanged_apart_from_breakdown_block(tmp_path):
    film = tmp_path / "demo"
    assert run("init", film, "--title", "Demo").exit_code == 0
    data = yaml.safe_load((film / "film.yaml").read_text())
    data.pop("breakdown")
    # Task 1 (audio config groundwork) added the `audio` block to scaffold output;
    # its contents are asserted in test_init_scaffolds_audio_config above.
    data.pop("audio")
    # Task 2 (sheets config) added the `sheets` block to scaffold output.
    data.pop("sheets")
    assert data == {
        "title": "Demo", "fps": 16, "width": 832, "height": 480, "keyframe_scale": 1.5,
        "keyframe_template": "qwen_edit_2509_lightning", "video_template": "wan22_i2v_14b_lightning",
        "end_frame_template": "wan22_flf_14b_lightning",
        "comfy_url": "http://127.0.0.1:8188", "job_timeout_s": 7200,
        "brain": {
            "model": "sonnet",
            "frames_per_clip": 10,
            "image_px": 768,
            "keyframe_takes": 4,
            "video_takes": 2,
            "max_retry_minutes": 120,
            "min_duration_s": 2,
            "call_timeout_s": 300
        }}
    assert {d.name for d in (film / "bible/characters").iterdir()} == {"hero", "friend"}
    assert (film / "bible/locations/home/location.yaml").exists()
    shots = yaml.safe_load((film / "shots.yaml").read_text())
    assert [s["id"] for s in shots] == ["s01_sh01", "s01_sh02", "s01_sh03"]


def test_init_blank_makes_an_empty_loadable_project(tmp_path):
    film = tmp_path / "demo"
    assert run("init", film, "--title", "Demo", "--blank").exit_code == 0

    p = Project.load(film)
    assert p.shots == []
    assert p.characters == {}
    assert p.locations == {}
    assert (film / "workflows").is_dir()
    assert (film / "bible/characters").is_dir()
    assert (film / "bible/locations").is_dir()
    assert "Write your screenplay here." in (film / "script.md").read_text()

    data = yaml.safe_load((film / "film.yaml").read_text())
    assert data["breakdown"]["mode"] == "auto"


def test_help_lists_review_and_direct():
    r = run("--help")
    assert r.exit_code == 0
    assert "review" in r.output and "direct" in r.output


def test_help_lists_breakdown():
    r = run("--help")
    assert r.exit_code == 0
    assert "breakdown" in r.output


def test_init_blank_points_at_the_script_and_the_breakdown(tmp_path):
    film = tmp_path / "demo"
    r = run("init", film, "--title", "Demo", "--blank")
    assert r.exit_code == 0
    unwrapped = r.output.replace("\n", "")
    assert "script.md" in unwrapped and "breakdown" in unwrapped
    assert "reference" not in unwrapped  # nothing to add reference images to yet


def test_init_plain_still_points_at_reference_images(tmp_path):
    film = tmp_path / "demo"
    r = run("init", film, "--title", "Demo")
    assert r.exit_code == 0
    unwrapped = r.output.replace("\n", "")
    assert "reference" in unwrapped and "validate" in unwrapped


def test_init_blank_creates_no_sample_characters(tmp_path):
    film = tmp_path / "demo"
    assert run("init", film, "--title", "Demo", "--blank").exit_code == 0
    assert list((film / "bible/characters").iterdir()) == []


def test_make_drafter_fake_brain_env(make_project, monkeypatch):
    monkeypatch.setenv("FILMKIT_FAKE_BRAIN", "1")
    root = make_project()
    drafter, brain_runner = make_drafter(root, load_film(root))
    assert isinstance(drafter, FakeDrafter)
    assert brain_runner is None


def test_make_drafter_builds_a_claude_drafter_and_runner(make_project):
    root = make_project()
    drafter, brain_runner = make_drafter(root, load_film(root))
    assert isinstance(drafter, ClaudeDrafter)
    assert isinstance(brain_runner, ClaudeRunner)
    assert brain_runner is drafter.runner
    assert brain_runner.model == "sonnet"
    assert brain_runner.add_dirs == [root]
    assert drafter.staging == root / "brain/breakdown/staging"


def test_brain_usage_line_from_a_claude_runner():
    stats = RunnerStats(calls=3, turns=9, seconds=1.5, input_tokens=100, output_tokens=20, cost_usd=0.1)
    fake_runner = ClaudeRunner(model="sonnet", timeout_s=60, log_dir="/tmp/x", add_dirs=[])
    fake_runner.stats = stats
    line = _brain_usage_line(fake_runner)
    assert "3 call(s)" in line and "9 turn(s)" in line


def test_brain_usage_line_none_means_fake():
    assert _brain_usage_line(None) == "brain: fake"


def _write_breakdown_script(root):
    (root / "script.md").write_text(_BREAKDOWN_SCRIPT)


def test_breakdown_writes_shots_and_report(tmp_path):
    film = tmp_path / "demo"
    assert run("init", film, "--title", "Demo", "--blank").exit_code == 0
    _write_breakdown_script(film)

    r = run("breakdown", "-p", film, env={"FILMKIT_FAKE_BRAIN": "1"})
    assert r.exit_code == 0
    assert "brain: fake" in r.output
    report = film / "export/breakdown_report.md"
    unwrapped = r.output.replace("\n", "")
    assert "report:" in r.output and str(report) in unwrapped
    assert report.exists()
    assert "Total" in r.output

    shots = yaml.safe_load((film / "shots.yaml").read_text())
    assert len(shots) > 0


def test_breakdown_refuses_a_second_whole_film_run(tmp_path):
    film = tmp_path / "demo"
    run("init", film, "--title", "Demo", "--blank")
    _write_breakdown_script(film)
    assert run("breakdown", "-p", film, env={"FILMKIT_FAKE_BRAIN": "1"}).exit_code == 0

    r = run("breakdown", "-p", film, env={"FILMKIT_FAKE_BRAIN": "1"})
    assert r.exit_code == 2
    assert "--scene" in r.output
    assert "Traceback" not in r.output
    assert "drafted" not in r.output  # refused before spending a single drafter call


def test_breakdown_scene_redo_succeeds_after_a_whole_film_run(tmp_path):
    film = tmp_path / "demo"
    run("init", film, "--title", "Demo", "--blank")
    _write_breakdown_script(film)
    assert run("breakdown", "-p", film, env={"FILMKIT_FAKE_BRAIN": "1"}).exit_code == 0

    r = run("breakdown", "-p", film, "--scene", "s01", env={"FILMKIT_FAKE_BRAIN": "1"})
    assert r.exit_code == 0
    assert "Traceback" not in r.output


def test_breakdown_unknown_scene_fails_cleanly(tmp_path):
    film = tmp_path / "demo"
    run("init", film, "--title", "Demo", "--blank")
    _write_breakdown_script(film)
    assert run("breakdown", "-p", film, env={"FILMKIT_FAKE_BRAIN": "1"}).exit_code == 0

    r = run("breakdown", "-p", film, "--scene", "s99", env={"FILMKIT_FAKE_BRAIN": "1"})
    assert r.exit_code == 2
    assert "unknown scene" in r.output
    assert "Traceback" not in r.output


def test_breakdown_help_documents_accept_outline():
    r = run("breakdown", "--help")
    assert r.exit_code == 0
    assert "--accept-outline" in r.output


def test_breakdown_untouched_placeholder_script_fails_cleanly(tmp_path):
    film = tmp_path / "demo"
    run("init", film, "--title", "Demo", "--blank")

    r = run("breakdown", "-p", film, env={"FILMKIT_FAKE_BRAIN": "1"})
    assert r.exit_code == 2
    assert "Traceback" not in r.output


def test_breakdown_rejects_an_unknown_mode(tmp_path):
    film = tmp_path / "demo"
    run("init", film, "--title", "Demo", "--blank")
    _write_breakdown_script(film)

    r = run("breakdown", "-p", film, "--mode", "bogus", env={"FILMKIT_FAKE_BRAIN": "1"})
    assert r.exit_code == 2
    assert "Traceback" not in r.output
    assert "auto" in r.output and "scenes" in r.output


def test_breakdown_rejects_an_unknown_pace(tmp_path):
    film = tmp_path / "demo"
    run("init", film, "--title", "Demo", "--blank")
    _write_breakdown_script(film)

    r = run("breakdown", "-p", film, "--pace", "bogus", env={"FILMKIT_FAKE_BRAIN": "1"})
    assert r.exit_code == 2
    assert "Traceback" not in r.output
    assert "sparse" in r.output and "dense" in r.output


def test_breakdown_not_a_project_fails_cleanly(tmp_path):
    r = run("breakdown", "-p", tmp_path, env={"FILMKIT_FAKE_BRAIN": "1"})
    assert r.exit_code == 2
    assert "film.yaml" in r.output
    assert "Traceback" not in r.output


def test_direct_keyframes_reviews_with_the_fake_brain_and_reports(make_project):
    root = make_project()
    r = run("direct", "keyframes", "s01_sh01", "s01_sh02", "-p", root, env={"FILMKIT_FAKE_BRAIN": "1"})
    assert r.exit_code == 0
    assert "s01_sh01" in r.output and "s01_sh02" in r.output and "pass" in r.output
    assert "brain: fake" in r.output
    report = root / "export/review_report.md"
    unwrapped = r.output.replace("\n", "")   # rich hard-wraps long paths at the terminal width
    assert "report:" in r.output and str(report) in unwrapped
    assert report.exists()


def test_direct_keyframes_forced_failure_retakes_then_passes(make_project):
    root = make_project()
    r = run("direct", "keyframes", "s01_sh01", "-p", root,
            env={"FILMKIT_FAKE_BRAIN": "1", "FILMKIT_FAKE_BRAIN_FAIL": "s01_sh01"})
    assert r.exit_code == 0 and "pass" in r.output
    p = Project.load(root)
    assert len(p.list_takes("s01_sh01", "keyframe")) == 2


def test_approve_recommended_approves_passing_keyframes_and_is_idempotent(make_project):
    root = make_project()
    run("direct", "keyframes", "s01_sh01", "s01_sh02", "-p", root, env={"FILMKIT_FAKE_BRAIN": "1"})

    r = run("approve", "--recommended", "-p", root)
    assert r.exit_code == 0
    p = Project.load(root)
    assert p.shot("s01_sh01").status is Status.keyframe_approved
    assert p.shot("s01_sh02").status is Status.keyframe_approved

    r2 = run("approve", "--recommended", "-p", root)
    assert r2.exit_code == 0
    p2 = Project.load(root)
    assert p2.shot("s01_sh01").status is Status.keyframe_approved
    assert p2.shot("s01_sh02").status is Status.keyframe_approved


def test_approve_recommended_needs_no_brain(make_project):
    """The approve path only reads files on disk: it must never build a brain, so it
    works with no `claude` CLI and without FILMKIT_FAKE_BRAIN."""
    root = make_project()
    run("direct", "keyframes", "s01_sh01", "-p", root, env={"FILMKIT_FAKE_BRAIN": "1"})

    r = run("approve", "--recommended", "s01_sh01", "-p", root)
    assert r.exit_code == 0
    assert "brain:" not in r.output
    assert "report:" in r.output
    assert Project.load(root).shot("s01_sh01").status is Status.keyframe_approved


def test_direct_videos_then_approve_recommended_approves_the_video(make_project):
    root = make_project()
    run("direct", "keyframes", "s01_sh01", "-p", root, env={"FILMKIT_FAKE_BRAIN": "1"})
    run("approve", "--recommended", "s01_sh01", "-p", root)

    r = run("direct", "videos", "s01_sh01", "-p", root, env={"FILMKIT_FAKE_BRAIN": "1"})
    assert r.exit_code == 0

    r2 = run("approve", "--recommended", "s01_sh01", "-p", root)
    assert r2.exit_code == 0
    p = Project.load(root)
    assert p.shot("s01_sh01").status is Status.approved

    # Running it again must leave the human's approval exactly as it is.
    r3 = run("approve", "--recommended", "s01_sh01", "-p", root)
    assert r3.exit_code == 0
    p2 = Project.load(root)
    assert p2.shot("s01_sh01").status is Status.approved
    assert p2.shot("s01_sh01").approved.video == "v001"


def test_approve_recommended_rejects_an_unknown_shot_before_approving_anything(make_project):
    root = make_project()
    run("direct", "keyframes", "s01_sh01", "-p", root, env={"FILMKIT_FAKE_BRAIN": "1"})

    r = run("approve", "--recommended", "s01_sh01", "bogus_shot", "-p", root)
    assert r.exit_code == 2
    assert "unknown shot" in r.output
    assert "Traceback" not in r.output
    assert Project.load(root).shot("s01_sh01").approved.keyframe is None


def test_approve_recommended_skips_a_failing_shot_and_keeps_going(make_project):
    root = make_project()
    run("direct", "keyframes", "s01_sh01", "s01_sh02", "-p", root, env={"FILMKIT_FAKE_BRAIN": "1"})
    (root / "takes/s01_sh01/keyframe/k001.png").unlink()   # media gone after the review

    r = run("approve", "--recommended", "s01_sh01", "s01_sh02", "-p", root)
    assert r.exit_code == 0
    assert "media file is missing" in r.output.replace("\n", "")
    assert "Traceback" not in r.output
    p = Project.load(root)
    assert p.shot("s01_sh01").approved.keyframe is None
    assert p.shot("s01_sh02").approved.keyframe == "k001"   # the loop carried on


def test_approve_recommended_skip_line_names_keyframe_video(make_project):
    root = make_project()   # s01_sh01 has no takes and no dialogue at all yet

    r = run("approve", "--recommended", "s01_sh01", "-p", root)
    assert r.exit_code == 0
    assert "skipped s01_sh01 keyframe/video: no takes yet" in r.output


def test_review_all_takes_writes_review_files(make_project):
    root = make_project()
    run("keyframes", "s01_sh01", "-p", root)   # plain generate: no review yet

    r = run("review", "s01_sh01", "--all-takes", "-p", root, env={"FILMKIT_FAKE_BRAIN": "1"})
    assert r.exit_code == 0
    p = Project.load(root)
    assert read_review(p, "s01_sh01", "k001") is not None


def test_approve_shot_take_with_recommended_is_a_usage_error(make_project):
    root = make_project()
    r = run("approve", "s01_sh01", "k001", "--recommended", "-p", root)
    assert r.exit_code == 2


def test_review_unknown_shot_fails_cleanly(make_project):
    root = make_project()
    r = run("review", "bogus_shot", "-p", root, env={"FILMKIT_FAKE_BRAIN": "1"})
    assert r.exit_code == 2
    assert "unknown shot" in r.output
    assert "Traceback" not in r.output


def test_approve_recommended_accepts_two_shot_ids(make_project):
    root = make_project()
    run("direct", "keyframes", "s01_sh01", "s01_sh02", "-p", root, env={"FILMKIT_FAKE_BRAIN": "1"})

    r = run("approve", "--recommended", "s01_sh01", "s01_sh02", "-p", root, env={"FILMKIT_FAKE_BRAIN": "1"})
    assert r.exit_code == 0
    p = Project.load(root)
    assert p.shot("s01_sh01").status is Status.keyframe_approved
    assert p.shot("s01_sh02").status is Status.keyframe_approved


def test_approve_dialogue_take_sets_shot_duration(make_project):
    root = make_project()
    _setup_dialogue(root)

    r = run("approve", "-p", root, "s01_sh01", "d001")
    assert r.exit_code == 0
    assert "approved dialogue d001" in r.output
    assert "shot is now 2.44 s" in r.output
    p = Project.load(root)
    assert p.shot("s01_sh01").duration == 2.4375
    assert p.shot("s01_sh01").approved.dialogue == "d001"
    assert p.shot("s01_sh01").status is Status.planned            # never changed


def test_approve_dialogue_take_error_exits_2(make_project):
    root = make_project()
    _setup_dialogue(root, verdict=None)                            # unchecked, can't approve

    r = run("approve", "-p", root, "s01_sh01", "d001")
    assert r.exit_code == 2
    assert "Traceback" not in r.output


def test_approve_recommended_approves_dialogue_before_keyframe(make_project):
    root = make_project()
    _setup_dialogue(root)
    run("direct", "keyframes", "s01_sh01", "-p", root, env={"FILMKIT_FAKE_BRAIN": "1"})

    r = run("approve", "--recommended", "s01_sh01", "-p", root)
    assert r.exit_code == 0
    assert "approved dialogue d001" in r.output
    assert "shot is now 2.44 s" in r.output
    p = Project.load(root)
    assert p.shot("s01_sh01").approved.dialogue == "d001"
    assert p.shot("s01_sh01").duration == 2.4375
    assert p.shot("s01_sh01").status is Status.keyframe_approved   # keyframe pick still ran


def test_make_brain_passes_the_configured_effort_to_the_runner(make_project):
    root = make_project()
    data = yaml.safe_load((root / "film.yaml").read_text())
    data["brain"] = {"effort": "high"}
    (root / "film.yaml").write_text(yaml.safe_dump(data, sort_keys=False))

    brain = make_brain(Project.load(root))
    assert brain.runner.effort == "high"
    assert make_brain(Project.load(make_project("other"))).runner.effort is None


def test_brain_usage_line_reports_turns(make_project):
    brain = make_brain(Project.load(make_project()))
    brain.runner.stats = RunnerStats(calls=2, turns=7, seconds=3.0, input_tokens=10,
                                     output_tokens=5, cost_usd=0.5)
    assert isinstance(brain, ClaudeBrain)

    line = _brain_usage_line(brain)
    assert "2 call(s)" in line and "7 turn(s)" in line


def test_bench_missing_config_fails_cleanly(tmp_path):
    r = run("bench", tmp_path / "nope.yaml")
    assert r.exit_code == 2
    assert "Traceback" not in r.output


def test_bench_empty_config_fails_cleanly(tmp_path):
    cfg = tmp_path / "bench.yaml"
    cfg.write_text("")
    r = run("bench", cfg)
    assert r.exit_code == 2
    assert "Traceback" not in r.output


def test_bench_non_dict_config_fails_cleanly(tmp_path):
    cfg = tmp_path / "bench.yaml"
    cfg.write_text("- just\n- a\n- list\n")
    r = run("bench", cfg)
    assert r.exit_code == 2
    assert "Traceback" not in r.output


def test_bench_invalid_config_fails_cleanly_before_building_a_backend(tmp_path):
    cfg = tmp_path / "bench.yaml"
    cfg.write_text("prompt: p\nconfigs: []\n")   # empty configs list -> validate_config problem
    r = run("bench", cfg)
    assert r.exit_code == 2
    assert "Traceback" not in r.output


def test_status_table_does_not_truncate_the_status_column(tmp_path):
    film = tmp_path / "demo"
    run("init", film, "--title", "Demo")
    for cid in ("hero", "friend"):
        Image.new("RGB", (64, 64), "red").save(film / f"bible/characters/{cid}/refs/a_sheet.png")
    run("keyframes", "-p", film)
    run("approve", "-p", film, "s01_sh01", "k001")
    r = run("status", "-p", film)
    assert r.exit_code == 0
    assert "keyframe_approved" in r.output


def test_not_a_project(tmp_path):
    r = run("status", "-p", tmp_path)
    assert r.exit_code == 2 and "No film here" in r.output


def test_export_succeeds_with_only_missing_reference_images(tmp_path):
    # A voice-first project: dialogue approved, no reference images yet. Reference
    # images are needed to generate keyframes, not to export a timeline, so this
    # must still export (with warnings) instead of blocking.
    film = tmp_path / "demo"
    run("init", film, "--title", "Demo")
    r = run("validate", "-p", film)
    assert r.exit_code == 2 and "has no reference images" in r.output

    r = run("export", "-p", film)
    assert r.exit_code == 0
    assert "warning" in r.output and "has no reference images" in r.output
    assert (film / "export/timeline.fcpxml").exists() and (film / "export/contact_sheet.png").exists()


def test_export_still_blocks_on_a_problem_other_than_missing_refs(make_project):
    root = make_project()
    _setup_dialogue(root)   # its sidecar names a d001.wav that is never actually written
    run("approve", "-p", root, "s01_sh01", "d001")
    for f in (root / "bible/characters/mira/refs").iterdir():
        f.unlink()   # a missing-refs warning alongside a real, blocking problem

    r = run("export", "-p", root)
    assert r.exit_code == 2
    assert "approved dialogue take 'd001' is missing or failed" in r.output
    assert not (root / "export/timeline.fcpxml").exists()


def test_export_fails_cleanly_instead_of_crashing_on_a_bad_approval(tmp_path):
    film = tmp_path / "demo"
    run("init", film, "--title", "Demo")
    for cid in ("hero", "friend"):
        Image.new("RGB", (64, 64), "red").save(film / f"bible/characters/{cid}/refs/a_sheet.png")
    assert run("keyframes", "-p", film).exit_code == 0
    assert run("approve", "-p", film, "s01_sh01", "k001").exit_code == 0
    assert run("videos", "-p", film).exit_code == 0
    assert run("approve", "-p", film, "s01_sh01", "v001").exit_code == 0
    # simulate the approved video's media going missing after approval (disk cleanup, ...):
    # build_fcpxml would call ffprobe on it and crash with an uncaught MediaError.
    (film / "takes/s01_sh01/video/v001.mp4").unlink()

    r = run("export", "-p", film)
    assert r.exit_code == 2
    assert "missing or failed" in r.output
    assert "Traceback" not in r.output


def test_validate_and_keyframes_warn_about_locations_without_refs(make_project):
    import shutil
    root = make_project()
    shutil.rmtree(root / "bible/locations/lighthouse/refs")
    r = run("validate", "-p", root)
    assert r.exit_code == 0 and "location 'lighthouse' has no reference image" in " ".join(r.output.split())
    r = run("keyframes", "s01_sh01", "-p", root)
    assert r.exit_code == 0 and "location 'lighthouse' has no reference image" in " ".join(r.output.split())
    r = run("direct", "keyframes", "s01_sh01", "-p", root, env={"FILMKIT_FAKE_BRAIN": "1"})
    assert "location 'lighthouse' has no reference image" in " ".join(r.output.split())


def test_init_points_to_sheets(tmp_path):
    r = run("init", tmp_path / "f")
    assert "acs film sheets draw" in " ".join(r.output.split())


def test_status_names_the_sound_step(make_project):
    root = make_project()
    r = runner.invoke(app, ["status", "-p", str(root)])
    assert r.exit_code == 0 and "sound next: acs film sound plan" in r.output


def test_preview_warns_about_stale_takes(make_project):
    from .conftest import approve_videos
    root = make_project()
    approve_videos(root)
    film = yaml.safe_load((root / "film.yaml").read_text())
    film["sound"] = {"enabled": False}
    (root / "film.yaml").write_text(yaml.safe_dump(film))
    shots = yaml.safe_load((root / "shots.yaml").read_text())
    shots[0]["action"] = "Mira waves from the window"
    (root / "shots.yaml").write_text(yaml.safe_dump(shots, sort_keys=False))
    warnings = ["warning: s01_sh01: keyframe is stale (action or camera changed)",
                "warning: s01_sh01: video is stale (its keyframe is stale)"]

    r = run("preview", "-p", root)
    assert r.exit_code == 0, r.output
    lines = r.output.splitlines()
    assert lines[:2] == warnings and lines[2].startswith("preview: ")

    r = run("export", "-p", root)
    assert r.exit_code == 0, r.output
    lines = r.output.splitlines()
    assert lines[:2] == warnings and lines[2].startswith("timeline: ")
