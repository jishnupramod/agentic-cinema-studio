from __future__ import annotations

import hashlib
import re
from pathlib import Path

import pytest
from PIL import Image

from filmkit.brain import CHECKS, Attempt, BrainError, Revision, finalize_review
from filmkit.brain.claude import (
    REVIEW_SCHEMA,
    REVIEW_SYSTEM,
    REVISE_SCHEMA,
    REVISE_SYSTEM,
    ClaudeBrain,
    _cache_dir_for,
)
from filmkit.brain.frames import frame_label
from filmkit.brain.runner import BrainCall
from filmkit.media import make_test_clip
from filmkit.models import BrainConfig, Character, Shot, TakeOverrides, TakeRecord
from filmkit.project import Project


class StubRunner:
    """Records every (prompt, schema, system, call) it is asked and replays
    canned reply dicts from a queue, in order."""

    def __init__(self, responses: list[dict]) -> None:
        self.responses = list(responses)
        self.requests: list[tuple[str, dict, str, BrainCall]] = []

    def ask(self, prompt: str, schema: dict, system: str, call: BrainCall) -> dict:
        self.requests.append((prompt, schema, system, call))
        return self.responses.pop(0)


def _write_keyframe_take(project: Project, shot_id: str, take_id: str, *,
                          overrides: TakeOverrides | None = None) -> TakeRecord:
    take_dir = project.take_dir(shot_id, "keyframe")
    Image.new("RGB", (64, 64), (10, 120, 200)).save(take_dir / f"{take_id}.png")
    rec = TakeRecord(take_id=take_id, shot_id=shot_id, outcome="ok", file=f"{take_id}.png",
                      prompt="a rendered keyframe", overrides=overrides)
    project.write_take(rec)
    return rec


def _write_video_take(project: Project, shot_id: str, take_id: str, *,
                       source_keyframe: str | None = None, end_keyframe: str | None = None,
                       overrides: TakeOverrides | None = None) -> TakeRecord:
    take_dir = project.take_dir(shot_id, "video")
    make_test_clip(take_dir / f"{take_id}.mp4", frames=17, fps=16, width=320, height=192)
    rec = TakeRecord(take_id=take_id, shot_id=shot_id, outcome="ok", file=f"{take_id}.mp4",
                      prompt="a rendered video", source_keyframe=source_keyframe,
                      end_keyframe=end_keyframe, overrides=overrides)
    project.write_take(rec)
    return rec


# --- class basics -------------------------------------------------------------


def test_claude_brain_name_and_prompt_version():
    assert ClaudeBrain.name == "claude"
    assert ClaudeBrain.PROMPT_VERSION == "review-4"


# --- REVIEW_SYSTEM / REVISE_SYSTEM: exact text ---------------------------------


def test_review_system_exact_text():
    expected = (
        "You are the continuity and quality reviewer for an animated film made with AI image and video models.\n"
        "You will be given file paths to images. Read every listed image with the Read tool before judging."
        " Read all listed images in one parallel batch of Read calls.\n"
        "Judge only what is visible. Be strict about identity, cast and artifacts, and practical about style.\n"
        "A \"blocker\" is anything that would make a filmmaker reject the take: a wrong, missing, duplicated or extra\n"
        "character; a character that no longer matches its reference; a place that clearly contradicts its location\n"
        "reference (a different building, layout or palette — a different camera angle or framing of the same place\n"
        "is fine); the requested action or expression not\n"
        "happening or not being held when the shot asks for it; text, watermarks, deformities, garbage, checkerboard\n"
        "patterns or objects that duplicate, pop in or vanish; a first frame that does not match the start keyframe\n"
        "or a last frame that does not match the requested end frame. Everything else worth mentioning is \"minor\".\n"
        "A brief natural blink is never a blocker. When a take was made with reworded text, judge it against what\n"
        "the shot asks for; the wording used for the take is context, not an extra requirement.\n"
        "When frames are given they are in time order and labelled with timestamps; cite the timestamps of the\n"
        "frames that show each problem. Reply only through the structured output."
    )
    assert REVIEW_SYSTEM == expected


def test_revise_system_exact_text():
    expected = (
        "You rewrite prompts for a local AI video pipeline after a take failed review. Facts about this pipeline:\n"
        "the video model runs with a 4-step distillation LoRA at cfg 1, so text steers motion only weakly and the\n"
        "model tends to relax held poses and expressions back to neutral; the first frame is fixed by an approved\n"
        "keyframe image. What works: describe one simple action; say explicitly what must NOT change (\"the door\n"
        "stays open\", \"she is the only person in the scene\", \"his arm stays raised\"); for a held pose or expression\n"
        "describe stillness and shorten the shot; never describe an action that lets the model open or close\n"
        "something that could reveal invented content. You may shorten the shot (never lengthen it) and, for video,\n"
        "set end_frame to \"hold\" so the clip must end on the same image it starts from — use that when the failure\n"
        "is a pose or expression drifting. For keyframes only the wording can change. Never repeat wording that was\n"
        "already tried. Do not mention style, character appearance or location: those are added automatically.\n"
        "Reply only through the structured output."
    )
    assert REVISE_SYSTEM == expected


# --- schemas --------------------------------------------------------------------


def test_review_schema_structure_and_required():
    assert REVIEW_SCHEMA["type"] == "object"
    assert REVIEW_SCHEMA["additionalProperties"] is False
    assert REVIEW_SCHEMA["required"] == ["verdict", "checks", "problems", "summary"]

    checks_schema = REVIEW_SCHEMA["properties"]["checks"]
    assert checks_schema["additionalProperties"] is False
    assert set(checks_schema["required"]) == set(CHECKS)
    for name in CHECKS:
        check_prop = checks_schema["properties"][name]
        assert check_prop["additionalProperties"] is False
        assert check_prop["required"] == ["ok", "note"]

    problems_items = REVIEW_SCHEMA["properties"]["problems"]["items"]
    assert problems_items["additionalProperties"] is False
    assert set(problems_items["required"]) == {"severity", "what", "frames"}
    assert problems_items["properties"]["severity"]["enum"] == ["blocker", "minor"]
    assert problems_items["properties"]["frames"]["items"] == {"type": "string"}


def test_revise_schema_structure_and_required():
    assert REVISE_SCHEMA["type"] == "object"
    assert set(REVISE_SCHEMA["required"]) == {"prompt", "rationale"}
    assert "duration" in REVISE_SCHEMA["properties"]
    assert "end_frame" in REVISE_SCHEMA["properties"]
    assert REVISE_SCHEMA["properties"]["end_frame"]["enum"] == ["hold"]


# --- review_keyframe --------------------------------------------------------------


def test_review_keyframe_prompt_action_refs_and_take_path(make_project):
    project = Project.load(make_project())
    shot = project.shot("s01_sh01")  # characters=["mira"], location="lighthouse"
    take = _write_keyframe_take(project, shot.id, "k001")

    runner = StubRunner([{"verdict": "pass", "checks": {}, "problems": [], "summary": "ok"}])
    config = BrainConfig()
    brain = ClaudeBrain(runner, config)

    review = brain.review_keyframe(project, shot, take)

    assert len(runner.requests) == 1
    prompt, schema, system, call = runner.requests[0]
    assert schema is REVIEW_SCHEMA
    assert system is REVIEW_SYSTEM
    assert call == BrainCall(kind="review", shot_id="s01_sh01", take_id="k001")

    assert shot.action in prompt

    # Cache paths are namespaced by the source's own directory relative to the
    # project root (not a single flat directory), so different sources never
    # collide on the same cached file.
    mira_ref = project.character_refs("mira")[0]
    expected_ref_path = (
        project.root / "brain/cache/bible/characters/mira/refs" / f"a_sheet_{config.image_px}.jpg"
    )
    assert str(expected_ref_path) in prompt
    assert expected_ref_path.exists()

    expected_take_path = project.root / "brain/cache/takes/s01_sh01/keyframe" / f"k001_{config.image_px}.jpg"
    assert str(expected_take_path) in prompt
    assert expected_take_path.exists()

    assert review.verdict == "pass"
    assert review.model == config.model
    assert review.prompt_version == "review-4"
    assert review.frames_shown == []


def test_two_characters_sharing_a_ref_filename_get_distinct_cache_paths(make_project):
    project = Project.load(make_project())
    # mira and tom both keep their reference sheet at "a_sheet.png" (a very
    # plausible naming convention), but with different content and dimensions.
    mira_ref = project.root / "bible/characters/mira/refs/a_sheet.png"
    tom_ref = project.root / "bible/characters/tom/refs/a_sheet.png"
    Image.new("RGB", (300, 200), (250, 10, 10)).save(mira_ref)   # red, wide
    Image.new("RGB", (100, 400), (10, 250, 10)).save(tom_ref)    # green, tall

    shot = Shot(id="s99_two", scene="s99", duration=2, characters=["mira", "tom"],
                action="Mira and Tom stand together")
    take = _write_keyframe_take(project, shot.id, "k001")

    runner = StubRunner([{"problems": []}])
    brain = ClaudeBrain(runner, BrainConfig())
    brain.review_keyframe(project, shot, take)

    prompt = runner.requests[0][0]
    mira_cache = project.root / "brain/cache/bible/characters/mira/refs/a_sheet_768.jpg"
    tom_cache = project.root / "brain/cache/bible/characters/tom/refs/a_sheet_768.jpg"

    assert mira_cache != tom_cache
    assert str(mira_cache) in prompt
    assert str(tom_cache) in prompt

    with Image.open(mira_cache) as img:
        assert img.size == (300, 200)
        r, g, _ = img.getpixel((img.width // 2, img.height // 2))
        assert r > g  # mira's sheet is red
    with Image.open(tom_cache) as img:
        assert img.size == (100, 400)
        r, g, _ = img.getpixel((img.width // 2, img.height // 2))
        assert g > r  # tom's sheet is green


def test_keyframe_takes_of_different_shots_with_same_take_id_get_distinct_cache_paths(make_project):
    project = Project.load(make_project())
    shot1 = project.shot("s01_sh01")
    shot2 = project.shot("s01_sh02")

    take1 = _write_keyframe_take(project, shot1.id, "k001")
    take2 = _write_keyframe_take(project, shot2.id, "k001")

    runner = StubRunner([{"problems": []}, {"problems": []}])
    brain = ClaudeBrain(runner, BrainConfig())

    brain.review_keyframe(project, shot1, take1)
    brain.review_keyframe(project, shot2, take2)

    prompt1, prompt2 = runner.requests[0][0], runner.requests[1][0]

    cache1 = project.root / "brain/cache/takes/s01_sh01/keyframe/k001_768.jpg"
    cache2 = project.root / "brain/cache/takes/s01_sh02/keyframe/k001_768.jpg"

    assert cache1 != cache2
    assert cache1.exists() and cache2.exists()
    assert str(cache1) in prompt1
    assert str(cache2) in prompt2
    assert str(cache2) not in prompt1
    assert str(cache1) not in prompt2


def test_cache_dir_for_source_outside_project_root_uses_hashed_bucket(make_project, tmp_path):
    project = Project.load(make_project())
    outside_dir = tmp_path / "outside_the_project"
    outside_dir.mkdir()
    external_source = outside_dir / "image.png"
    Image.new("RGB", (10, 10), (0, 0, 0)).save(external_source)

    cache_dir = _cache_dir_for(project, external_source)

    digest = hashlib.sha1(str(external_source.resolve().parent).encode()).hexdigest()[:8]
    assert cache_dir == project.root / "brain" / "cache" / "_external" / digest


def test_review_keyframe_location_section_present(make_project):
    project = Project.load(make_project())
    shot = project.shot("s01_sh01")  # has location "lighthouse"
    take = _write_keyframe_take(project, shot.id, "k001")

    runner = StubRunner([{"problems": []}])
    brain = ClaudeBrain(runner, BrainConfig())
    brain.review_keyframe(project, shot, take)

    prompt = runner.requests[0][0]
    assert "LOCATION" in prompt
    assert project.locations["lighthouse"].tokens in prompt


def test_review_keyframe_no_location_section_when_shot_has_none(make_project):
    project = Project.load(make_project())
    shot = project.shot("s01_sh02")  # no location in fixture
    take = _write_keyframe_take(project, shot.id, "k001")

    runner = StubRunner([{"problems": []}])
    brain = ClaudeBrain(runner, BrainConfig())
    brain.review_keyframe(project, shot, take)

    prompt = runner.requests[0][0]
    assert "LOCATION" not in prompt


def test_character_without_reference_image_has_no_reference_suffix(make_project):
    project = Project.load(make_project())
    project.characters["ghost"] = Character(name="Ghost", tokens="a translucent ghost")
    shot = Shot(id="s99_sh01", scene="s99", duration=2, characters=["ghost"], action="Ghost floats by")
    take = _write_keyframe_take(project, shot.id, "k001")

    runner = StubRunner([{"problems": []}])
    brain = ClaudeBrain(runner, BrainConfig())
    brain.review_keyframe(project, shot, take)

    prompt = runner.requests[0][0]
    ghost_line = next(line for line in prompt.splitlines() if line.startswith('- ghost '))
    assert ghost_line == '- ghost "Ghost": a translucent ghost'
    assert "reference image" not in ghost_line


def test_retake_wording_line_appears_when_override_prompt_set(make_project):
    project = Project.load(make_project())
    shot = project.shot("s01_sh01")
    take = _write_keyframe_take(project, shot.id, "k002", overrides=TakeOverrides(prompt="Mira smiles instead"))

    runner = StubRunner([{"problems": []}])
    brain = ClaudeBrain(runner, BrainConfig())
    brain.review_keyframe(project, shot, take)

    prompt = runner.requests[0][0]
    assert "Wording used for this take: Mira smiles instead" in prompt


def test_no_wording_line_when_no_override(make_project):
    project = Project.load(make_project())
    shot = project.shot("s01_sh01")
    take = _write_keyframe_take(project, shot.id, "k001")

    runner = StubRunner([{"problems": []}])
    brain = ClaudeBrain(runner, BrainConfig())
    brain.review_keyframe(project, shot, take)

    prompt = runner.requests[0][0]
    assert "Wording used for this take" not in prompt


def test_review_recomputes_verdict_via_finalize_review(make_project):
    project = Project.load(make_project())
    shot = project.shot("s01_sh01")
    take = _write_keyframe_take(project, shot.id, "k001")

    runner = StubRunner([{
        "verdict": "pass",
        "checks": {},
        "problems": [{"severity": "blocker", "what": "wrong face", "frames": []}],
        "summary": "looks fine",
    }])
    brain = ClaudeBrain(runner, BrainConfig())

    review = brain.review_keyframe(project, shot, take)

    assert review.verdict == "fail"
    assert "[verdict corrected from pass]" in review.summary
    assert review.blockers == 1


# --- review_video ------------------------------------------------------------------


def test_review_video_lists_frames_in_order_with_start_keyframe(make_project):
    project = Project.load(make_project())
    shot = project.shot("s01_sh01")
    _write_keyframe_take(project, shot.id, "k001")
    vtake = _write_video_take(project, shot.id, "v001", source_keyframe="k001")

    config = BrainConfig(frames_per_clip=4, image_px=160)
    runner = StubRunner([{"problems": []}])
    brain = ClaudeBrain(runner, config)

    review = brain.review_video(project, shot, vtake)

    prompt, schema, system, call = runner.requests[0]
    assert schema is REVIEW_SCHEMA
    assert system is REVIEW_SYSTEM
    assert call == BrainCall(kind="review", shot_id=shot.id, take_id="v001")

    frames_dir = project.frames_dir(shot.id, "v001")
    frame_files = sorted(frames_dir.glob("f*.jpg"))
    assert len(frame_files) == 4
    labels = [frame_label(p) for p in frame_files]
    for label, path in zip(labels, frame_files):
        assert f"- {label}: {path}" in prompt

    assert "FRAMES IN ORDER:" in prompt
    assert "START KEYFRAME:" in prompt
    assert "END FRAME" not in prompt

    assert review.frames_shown == labels
    assert review.frames_shown  # non-empty: sanity check


def test_review_video_includes_end_frame_only_when_end_keyframe_set(make_project):
    project = Project.load(make_project())
    shot = project.shot("s01_sh01")
    _write_keyframe_take(project, shot.id, "k001")
    _write_keyframe_take(project, shot.id, "k002")
    vtake = _write_video_take(project, shot.id, "v001", source_keyframe="k001", end_keyframe="k002")

    runner = StubRunner([{"problems": []}])
    brain = ClaudeBrain(runner, BrainConfig(frames_per_clip=3))

    brain.review_video(project, shot, vtake)

    prompt = runner.requests[0][0]
    assert "END FRAME (the clip must end on this image):" in prompt

    expected_end_path = project.root / "brain/cache/takes/s01_sh01/keyframe" / "k002_768.jpg"
    assert str(expected_end_path) in prompt
    assert expected_end_path.exists()


# --- revise --------------------------------------------------------------------------


def test_revise_prompt_lists_every_attempt_with_blockers_and_returns_revision(make_project):
    project = Project.load(make_project())
    shot = project.shot("s01_sh01")

    review1 = finalize_review(
        {"problems": [
            {"severity": "blocker", "what": "an extra character appears", "frames": ["0.50s"]},
            {"severity": "minor", "what": "slightly off color"},
        ]},
        shot_id=shot.id, take_id="k001", kind="keyframe", model="claude",
        prompt_version="review-1", frames_shown=[],
    )
    attempts = [
        Attempt(take_id="k001", prompt="Mira looks out of the window", overrides=None, review=review1),
        Attempt(take_id="k002", prompt="Mira looks out, brighter",
                 overrides=TakeOverrides(prompt="Make it brighter"), review=None),
    ]

    runner = StubRunner([{"prompt": "Mira gazes calmly out the window", "rationale": "avoid extra character"}])
    brain = ClaudeBrain(runner, BrainConfig())

    revision = brain.revise(project, shot, "keyframe", attempts)

    prompt, schema, system, call = runner.requests[0]
    assert schema is REVISE_SCHEMA
    assert system is REVISE_SYSTEM
    assert call == BrainCall(kind="revise", shot_id=shot.id, take_id="k002")

    assert "ATTEMPTS SO FAR" in prompt
    assert "k001" in prompt
    assert "k002" in prompt
    assert "Mira looks out of the window" in prompt
    assert "an extra character appears" in prompt
    assert "slightly off color" in prompt
    assert "Make it brighter" in prompt
    assert prompt.endswith("Write new wording for the next take.")

    # shot has no end_frame set: the line must be omitted, not "end_frame: None"
    assert "None" not in prompt
    assert "end_frame" not in prompt

    assert isinstance(revision, Revision)
    assert revision.prompt == "Mira gazes calmly out the window"
    assert revision.rationale == "avoid extra character"


def test_revise_prompt_includes_end_frame_line_when_shot_has_one(make_project):
    project = Project.load(make_project())
    project.update_shot("s01_sh01", lambda s: setattr(s, "end_frame", "hold"))
    shot = project.shot("s01_sh01")

    runner = StubRunner([{"prompt": "new wording", "rationale": "because"}])
    brain = ClaudeBrain(runner, BrainConfig())

    brain.revise(project, shot, "video", [])

    prompt = runner.requests[0][0]
    assert "end_frame: hold" in prompt
    assert "None" not in prompt


def test_revise_call_take_id_is_empty_when_no_attempts(make_project):
    project = Project.load(make_project())
    shot = project.shot("s01_sh01")

    runner = StubRunner([{"prompt": "new wording", "rationale": "because"}])
    brain = ClaudeBrain(runner, BrainConfig())

    brain.revise(project, shot, "keyframe", [])

    call = runner.requests[0][3]
    assert call == BrainCall(kind="revise", shot_id=shot.id, take_id="")


# --- absolute image paths ------------------------------------------------------

_IMAGE_PATH_RE = re.compile(r"(\S+\.(?:jpg|jpeg|png))")


def _image_paths(prompt: str) -> list[Path]:
    return [Path(m) for m in _IMAGE_PATH_RE.findall(prompt)]


def test_review_prompts_use_absolute_image_paths_for_a_relative_project(make_project, monkeypatch):
    """The reviewer runs with its own cwd, so a project opened as `-p my-film` must
    still hand it paths it can actually read."""
    root = make_project()
    monkeypatch.chdir(root.parent)
    project = Project.load(Path(root.name))       # relative, as `-p my-film` gives it
    assert project.root.is_absolute()

    shot = project.shot("s01_sh01")
    ktake = _write_keyframe_take(project, shot.id, "k001")
    vtake = _write_video_take(project, shot.id, "v001", source_keyframe="k001", end_keyframe="k001")

    runner = StubRunner([{"problems": []}, {"problems": []}])
    brain = ClaudeBrain(runner, BrainConfig(frames_per_clip=3))
    brain.review_keyframe(project, shot, ktake)
    brain.review_video(project, shot, vtake)

    for prompt, *_ in runner.requests:
        paths = _image_paths(prompt)
        assert paths, "prompt listed no images at all"
        for path in paths:
            assert path.is_absolute(), f"relative image path in prompt: {path}"
            assert path.exists(), f"image path in prompt does not exist: {path}"


# --- effective duration ---------------------------------------------------------


def test_review_prompt_shows_the_takes_own_shortened_duration(make_project):
    project = Project.load(make_project())
    shot = project.shot("s01_sh01")   # duration 1.0 in the fixture
    take = _write_keyframe_take(project, shot.id, "k002", overrides=TakeOverrides(duration=0.5))

    runner = StubRunner([{"problems": []}])
    ClaudeBrain(runner, BrainConfig()).review_keyframe(project, shot, take)

    prompt = runner.requests[0][0]
    assert "duration: 0.5" in prompt
    assert "duration: 1.0" not in prompt


def test_review_prompt_falls_back_to_the_shots_duration(make_project):
    project = Project.load(make_project())
    shot = project.shot("s01_sh01")
    take = _write_keyframe_take(project, shot.id, "k001")

    runner = StubRunner([{"problems": []}])
    ClaudeBrain(runner, BrainConfig()).review_keyframe(project, shot, take)

    assert "duration: 1.0" in runner.requests[0][0]


# --- failures contained as BrainError ---------------------------------------------


class RaisingRunner:
    """A runner that must never be reached (the failure happens before the call)."""

    def ask(self, prompt, schema, system, call):
        raise AssertionError("the runner should not have been called")


def test_unparseable_reply_becomes_invalid_reply_brain_error(make_project):
    project = Project.load(make_project())
    shot = project.shot("s01_sh01")
    take = _write_keyframe_take(project, shot.id, "k001")

    runner = StubRunner([{"problems": [{"severity": "major", "what": "odd", "frames": []}]}])
    brain = ClaudeBrain(runner, BrainConfig())

    with pytest.raises(BrainError) as exc_info:
        brain.review_keyframe(project, shot, take)
    assert exc_info.value.kind == "invalid_reply"
    assert not exc_info.value.unavailable


def test_unparseable_revision_becomes_invalid_reply_brain_error(make_project):
    project = Project.load(make_project())
    shot = project.shot("s01_sh01")

    runner = StubRunner([{"rationale": "no prompt field at all"}])
    brain = ClaudeBrain(runner, BrainConfig())

    with pytest.raises(BrainError) as exc_info:
        brain.revise(project, shot, "keyframe", [])
    assert exc_info.value.kind == "invalid_reply"


def test_missing_take_image_becomes_failed_brain_error(make_project):
    project = Project.load(make_project())
    shot = project.shot("s01_sh01")
    take = _write_keyframe_take(project, shot.id, "k001")
    project.take_file(shot.id, "k001").unlink()

    brain = ClaudeBrain(RaisingRunner(), BrainConfig())

    with pytest.raises(BrainError) as exc_info:
        brain.review_keyframe(project, shot, take)
    assert exc_info.value.kind == "failed"
    assert not exc_info.value.unavailable


def test_truncated_take_image_becomes_failed_brain_error(make_project):
    project = Project.load(make_project())
    shot = project.shot("s01_sh01")
    take = _write_keyframe_take(project, shot.id, "k001")
    project.take_file(shot.id, "k001").write_bytes(b"\x89PNG\r\n\x1a\n truncated")

    brain = ClaudeBrain(RaisingRunner(), BrainConfig())

    with pytest.raises(BrainError) as exc_info:
        brain.review_keyframe(project, shot, take)
    assert exc_info.value.kind == "failed"


def test_unreadable_video_becomes_failed_brain_error(make_project):
    project = Project.load(make_project())
    shot = project.shot("s01_sh01")
    _write_keyframe_take(project, shot.id, "k001")
    vtake = _write_video_take(project, shot.id, "v001", source_keyframe="k001")
    project.take_file(shot.id, "v001").write_bytes(b"not a video")

    brain = ClaudeBrain(RaisingRunner(), BrainConfig())

    with pytest.raises(BrainError) as exc_info:
        brain.review_video(project, shot, vtake)
    assert exc_info.value.kind == "failed"


def _location_line(make_project, strip_refs: bool) -> str:
    import shutil
    root = make_project()
    if strip_refs:
        shutil.rmtree(root / "bible/locations/lighthouse/refs")
    project = Project.load(root)
    shot = project.shot("s01_sh01")  # has location "lighthouse"
    take = _write_keyframe_take(project, shot.id, "k001")
    runner = StubRunner([{"problems": []}])
    ClaudeBrain(runner, BrainConfig()).review_keyframe(project, shot, take)
    return runner.requests[0][0].split("LOCATION\n", 1)[1].split("\n", 1)[0]


def test_review_keyframe_shows_the_location_reference_image(make_project):
    line = _location_line(make_project, strip_refs=False)
    assert line.startswith("inside a stone lighthouse — reference image: ")
    assert line.endswith(".jpg") and "brain/cache" in line


def test_review_keyframe_location_without_refs_has_no_image(make_project):
    assert _location_line(make_project, strip_refs=True) == "inside a stone lighthouse"


def test_review_prompt_version_and_place_rule():
    from filmkit.brain.claude import REVIEW_SYSTEM
    assert ClaudeBrain.PROMPT_VERSION == "review-4"
    flat = " ".join(REVIEW_SYSTEM.split())
    assert "contradicts its location reference" in flat
    assert "a different camera angle or framing of the same place is fine" in flat
