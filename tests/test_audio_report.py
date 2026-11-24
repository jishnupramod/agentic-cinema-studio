from __future__ import annotations

import yaml

from filmkit.audio.direct import DialogueResult
from filmkit.audio.report import write_dialogue_report
from filmkit.audio.takes import DialogueTake, write_dialogue_take
from filmkit.audio.voices import VoiceSpec, reference_path, save_voice, voice_hash
from filmkit.models import BreakdownConfig, Film, TakeRecord
from filmkit.project import Project

LINE = "It will reach the sea."


def _film(**breakdown_overrides):
    return Film(title="Test", keyframe_template="fake_image", video_template="fake_video",
                breakdown=BreakdownConfig(**breakdown_overrides))


def _set_dialogue(root, dialogue: dict) -> None:
    shots = yaml.safe_load((root / "shots.yaml").read_text())
    for s in shots:
        if s["id"] in dialogue:
            s["dialogue"] = dialogue[s["id"]]
    (root / "shots.yaml").write_text(yaml.safe_dump(shots, sort_keys=False))


def _voice(root, cid, **spec_kw):
    fields = dict(instruct="female, young", seed=7, ref_text="Hello there.", approved="a001")
    fields.update(spec_kw)
    save_voice(root, cid, VoiceSpec(**fields))
    path = reference_path(root, cid)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"reference-audio")


def _dialogue_take(root, shot_id="s01_sh01", take_id="d001", **kw):
    fields = dict(take_id=take_id, shot_id=shot_id, outcome="ok", speaker="mira", text=LINE,
                  engine="omnivoice", voice_hash=voice_hash(root, "mira"), file=f"{take_id}.wav",
                  duration=2.13, verdict="pass", seed=7, transcript=LINE, wer=0.0)
    fields.update(kw)
    take = DialogueTake(**fields)
    write_dialogue_take(root, take)
    return take


def _video_take(project, shot_id="s01_sh01", take_id="v001"):
    d = project.take_dir(shot_id, "video")
    rec = TakeRecord(take_id=take_id, shot_id=shot_id, outcome="ok", file=f"{take_id}.mp4")
    (d / f"{take_id}.json").write_text(rec.model_dump_json())
    (d / f"{take_id}.mp4").write_bytes(b"video")


def _setup(make_project, dialogue=None):
    root = make_project()
    dialogue = {"s01_sh01": f"MIRA: {LINE}"} if dialogue is None else dialogue
    _set_dialogue(root, dialogue)
    _voice(root, "mira")
    return root


# --- title / basic structure ---------------------------------------------------------


def test_writes_export_dialogue_report_md_and_returns_its_path(make_project):
    root = _setup(make_project)
    project = Project.load(root)

    path = write_dialogue_report(project, None)

    assert path == root / "export/dialogue_report.md"
    assert path.exists()
    assert path.read_text().startswith("# Dialogue report")


# --- run summary -----------------------------------------------------------------------


def test_no_run_summary_when_result_is_none(make_project):
    root = _setup(make_project)
    project = Project.load(root)

    text = write_dialogue_report(project, None).read_text()

    assert "## Run summary" not in text


def test_run_summary_reports_takes_generated_and_failed(make_project):
    root = _setup(make_project)
    project = Project.load(root)
    result = DialogueResult(takes_generated=3, takes_failed=1)

    text = write_dialogue_report(project, result).read_text()

    assert "## Run summary" in text
    assert "- Takes generated: 3" in text
    assert "- Takes failed: 1" in text
    assert "- Stopped:" not in text


def test_run_summary_reports_stopped_reason(make_project):
    root = _setup(make_project)
    project = Project.load(root)
    result = DialogueResult(stopped="voicestudio is not running")

    text = write_dialogue_report(project, result).read_text()

    assert "- Stopped: voicestudio is not running" in text


# --- voices section --------------------------------------------------------------------


def test_voices_section_lists_only_speaking_characters(make_project):
    root = _setup(make_project)  # only mira speaks (s01_sh01)
    project = Project.load(root)

    text = write_dialogue_report(project, None).read_text()

    assert "## Voices" in text
    assert "mira" in text
    assert "tom" not in text


def test_voices_section_shows_source_instruct_approved_and_ready(make_project):
    root = _setup(make_project)
    project = Project.load(root)

    text = write_dialogue_report(project, None).read_text()

    assert "source: design" in text
    assert "instruct: female, young" in text
    assert "approved: a001" in text
    assert "ready" in text


def test_voices_section_shows_the_not_ready_reason(make_project):
    root = make_project()
    _set_dialogue(root, {"s01_sh01": f"MIRA: {LINE}"})
    save_voice(root, "mira", VoiceSpec(description="a girl"))  # no approval yet
    project = Project.load(root)

    text = write_dialogue_report(project, None).read_text()

    assert "voice not approved — run voices approve" in text


def test_no_voices_section_when_nobody_speaks(make_project):
    root = make_project()
    project = Project.load(root)

    text = write_dialogue_report(project, None).read_text()

    assert "## Voices" not in text


# --- shots without a line are omitted --------------------------------------------------


def test_shot_with_no_dialogue_produces_no_section(make_project):
    root = _setup(make_project)  # only s01_sh01 has dialogue
    project = Project.load(root)

    text = write_dialogue_report(project, None).read_text()

    assert "## s01_sh02" not in text
    assert "## s02_sh01" not in text


# --- skipped: unparseable line / voice not ready ----------------------------------------


def test_shot_with_unparseable_line_is_flagged_skipped_with_reason(make_project):
    root = make_project()
    _set_dialogue(root, {"s01_sh01": "no colon here"})
    project = Project.load(root)

    text = write_dialogue_report(project, None).read_text()

    assert "## s01_sh01 — skipped" in text
    assert "dialogue line has no speaker" in text


def test_shot_with_voice_not_ready_is_flagged_skipped(make_project):
    root = make_project()
    _set_dialogue(root, {"s01_sh01": f"MIRA: {LINE}"})
    project = Project.load(root)  # no voice.yaml at all for mira

    text = write_dialogue_report(project, None).read_text()

    assert "## s01_sh01 — skipped" in text
    assert "voice for mira not ready" in text


def test_malformed_voice_yaml_is_reported_not_raised_and_matches_the_loops_reason(make_project):
    root = make_project()
    _set_dialogue(root, {"s01_sh01": f"MIRA: {LINE}"})
    (root / "bible/characters/mira/voice").mkdir(parents=True)
    (root / "bible/characters/mira/voice/voice.yaml").write_text("source: not-a-real-source\n")
    project = Project.load(root)

    from filmkit.audio.direct import line_status
    expected_reason = line_status(project, project.shot("s01_sh01")).reason

    text = write_dialogue_report(project, None).read_text()

    assert "## s01_sh01 — skipped" in text
    assert "voice.yaml" in text
    assert " ".join(expected_reason.split()) in text   # the report collapses whitespace for a cell
    # The voices section must not raise either -- it reports the same problem as a line.
    assert "## Voices" in text
    assert "- mira —" in text


# --- pass / needs_you / approved flags ---------------------------------------------------


def test_shot_with_a_passing_take_shows_pass_recommended_and_approve_command(make_project):
    root = _setup(make_project)
    _dialogue_take(root)
    project = Project.load(root)

    text = write_dialogue_report(project, None).read_text()

    assert "## s01_sh01 — pass" in text
    assert "Speaker: mira" in text
    assert f'Line: "{LINE}"' in text
    assert "Recommended: d001" in text
    assert f"acs film approve -p {project.root} s01_sh01 d001" in text


def test_shot_with_only_a_failing_take_shows_needs_you_without_approve_command(make_project):
    root = _setup(make_project)
    _dialogue_take(root, verdict="fail", reasons=["wer too high"], wer=0.5)
    project = Project.load(root)

    text = write_dialogue_report(project, None).read_text()

    assert "## s01_sh01 — needs_you" in text
    assert "Recommended: d001" in text
    assert "acs film approve" not in text


def test_shot_with_no_usable_take_shows_needs_you_with_error_reason(make_project):
    root = _setup(make_project)
    _dialogue_take(root, outcome="failed", verdict=None, file=None, duration=None,
                    error="engine unavailable")
    project = Project.load(root)

    text = write_dialogue_report(project, None).read_text()

    assert "## s01_sh01 — needs_you" in text
    assert "no usable take" in text


def test_shot_with_delivery_hint_included(make_project):
    root = _setup(make_project, dialogue={"s01_sh01": f"MIRA: (softly) {LINE}"})
    project = Project.load(root)

    text = write_dialogue_report(project, None).read_text()

    assert "softly" in text


def test_approved_take_shows_approved_flag_not_pass(make_project):
    root = _setup(make_project)
    _dialogue_take(root)
    project = Project.load(root)
    project.update_shot("s01_sh01", lambda s: setattr(s.approved, "dialogue", "d001"))
    project = Project.load(root)

    text = write_dialogue_report(project, None).read_text()

    assert "## s01_sh01 — approved" in text


# --- Tried table -------------------------------------------------------------------------


def test_tried_table_lists_take_seed_duration_wer_verdict_and_transcript(make_project):
    root = _setup(make_project)
    _dialogue_take(root)
    project = Project.load(root)

    text = write_dialogue_report(project, None).read_text()

    assert "Tried:" in text
    assert "| d001 | 7 |" in text
    assert LINE in text  # transcript


def test_tried_table_escapes_a_pipe_in_transcript_or_reasons(make_project):
    root = _setup(make_project)
    _dialogue_take(root, verdict="fail", reasons=["a | b"], transcript="weird | text")
    project = Project.load(root)

    text = write_dialogue_report(project, None).read_text()

    assert "a \\| b" in text
    assert "weird \\| text" in text


# --- duration-on-approval line ------------------------------------------------------------


def test_duration_line_before_video_exists(make_project):
    root = _setup(make_project)
    _dialogue_take(root, duration=2.13)
    project = Project.load(root)

    text = write_dialogue_report(project, None).read_text()

    assert "approving sets the shot to" in text
    assert f"(now {project.shot('s01_sh01').duration:g} s)" in text


def test_no_overrun_warning_when_the_line_still_fits_after_video(make_project):
    root = _setup(make_project)
    _dialogue_take(root, duration=1.2)  # + tail_s 0.3 = 1.5, fits inside 2.0
    project = Project.load(root)
    _video_take(project)
    project.update_shot("s01_sh01", lambda s: setattr(s, "duration", 2.0))
    project = Project.load(root)

    text = write_dialogue_report(project, None).read_text()

    assert "approving sets the shot to" not in text
    assert "runs past the shot" not in text


def test_overrun_warning_when_the_line_no_longer_fits_after_video(make_project):
    root = _setup(make_project)
    _dialogue_take(root, duration=3.9)  # + tail_s 0.3 = 4.2
    project = Project.load(root)
    _video_take(project)
    project.update_shot("s01_sh01", lambda s: setattr(s, "duration", 2.0))
    project = Project.load(root)

    text = write_dialogue_report(project, None).read_text()

    assert "line runs past the shot by 2.2 s" in text


# --- determinism / atomicity ---------------------------------------------------------------


def test_regenerating_without_any_change_is_byte_identical(make_project):
    root = _setup(make_project)
    _dialogue_take(root)
    project = Project.load(root)

    first = write_dialogue_report(project, None).read_text()
    second = write_dialogue_report(project, None).read_text()

    assert first == second


def test_report_from_files_alone_needs_no_result(make_project):
    root = _setup(make_project)
    _dialogue_take(root)
    project = Project.load(root)

    path = write_dialogue_report(project, DialogueResult(takes_generated=1))
    with_result = path.read_text()
    without_result = write_dialogue_report(project, None).read_text()

    # Only the run-summary block differs; everything file-derived is identical.
    assert "## s01_sh01 — pass" in with_result
    assert "## s01_sh01 — pass" in without_result


def test_delivery_applied_and_ignored_are_shown(make_project):
    root = _setup(make_project, dialogue={"s01_sh01": f"MIRA: (whispering) {LINE}",
                                          "s01_sh02": f"MIRA: (softly) {LINE}"})
    _dialogue_take(root, delivery="whispering", delivery_applied="whisper")
    _dialogue_take(root, shot_id="s01_sh02", delivery="softly", delivery_ignored=["softly"])
    project = Project.load(root)

    text = write_dialogue_report(project, None).read_text()
    sh01, sh02 = text.split("## s01_sh02")

    assert "delivery: whisper applied" in sh01
    assert "not supported" not in sh01
    assert "delivery 'softly' not supported by this voice engine — recorded only" in sh02
    assert "delivery:" not in sh02


def test_no_delivery_line_for_an_older_take_without_the_fields(make_project):
    root = _setup(make_project, dialogue={"s01_sh01": f"MIRA: (whispering) {LINE}"})
    _dialogue_take(root, delivery="whispering")
    text = write_dialogue_report(Project.load(root), None).read_text()
    assert "delivery:" not in text and "not supported" not in text


# --- approval line: approved shots, unknown lengths, clamped lines, failed videos -----------


def test_approved_shot_shows_its_length_not_what_approving_would_do(make_project):
    root = _setup(make_project)
    _dialogue_take(root)
    project = Project.load(root)
    project.update_shot("s01_sh01", lambda s: (setattr(s.approved, "dialogue", "d001"),
                                               setattr(s, "duration", 2.4375)))
    project = Project.load(root)

    text = write_dialogue_report(project, None).read_text()

    assert "approved: shot is 2.4375 s" in text
    assert "approving sets the shot to" not in text


def test_unknown_take_length_says_the_shot_length_is_unchanged(make_project):
    root = _setup(make_project)
    _dialogue_take(root, duration=None, verdict="fail", reasons=["could not measure the take's length"])
    project = Project.load(root)

    text = write_dialogue_report(project, None).read_text()

    assert "Recommended: d001" in text
    assert "take length unknown — shot length unchanged" in text
    assert "approving sets the shot to" not in text


def test_line_longer_than_a_clip_warns_on_the_approval_line(make_project):
    root = _setup(make_project)
    _dialogue_take(root, duration=5.0, verdict="fail", reasons=["speech 5.0 s does not fit a 3.7 s slot"])
    project = Project.load(root)

    text = write_dialogue_report(project, None).read_text()

    assert "approving sets the shot to 4 s" in text
    assert "line runs past the shot by 1.3 s" in text


def test_a_failed_video_attempt_still_lets_approval_size_the_shot(make_project):
    root = _setup(make_project)
    _dialogue_take(root, duration=2.13)
    project = Project.load(root)
    d = project.take_dir("s01_sh01", "video")
    rec = TakeRecord(take_id="v001", shot_id="s01_sh01", outcome="failed", error="comfy crashed")
    (d / "v001.json").write_text(rec.model_dump_json())

    text = write_dialogue_report(Project.load(root), None).read_text()

    assert "approving sets the shot to 2.4375 s" in text


def test_clone_voice_line_with_a_hint_says_the_hint_is_ignored(make_project):
    root = _setup(make_project, dialogue={"s01_sh01": f"MIRA: (whispering) {LINE}"})
    _voice(root, "mira", source="clone", approved=None, instruct="")
    _dialogue_take(root, delivery="whispering")
    project = Project.load(root)

    text = write_dialogue_report(project, None).read_text()

    assert "delivery hint ignored for cloned voices" in text


def test_design_voice_line_with_a_hint_does_not_say_ignored(make_project):
    root = _setup(make_project, dialogue={"s01_sh01": f"MIRA: (whispering) {LINE}"})
    _dialogue_take(root, delivery="whispering", delivery_applied="whisper")
    text = write_dialogue_report(Project.load(root), None).read_text()
    assert "ignored for cloned voices" not in text
