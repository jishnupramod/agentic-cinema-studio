import fcntl
import os

import yaml
import pytest
from filmkit.models import Shot, TakeRecord, Status
from filmkit.project import (
    Project,
    ProjectError,
    atomic_write_text,
    load_film,
    read_bible,
    rewrite_shots,
    split_export_problems,
)
from filmkit.state import approve, mark_keyframe_ready


def test_load_reads_everything(make_project):
    p = Project.load(make_project())
    assert p.film.title == "Test Film"
    assert set(p.characters) == {"mira", "tom"}
    assert set(p.locations) == {"lighthouse"}
    assert [s.id for s in p.shots] == ["s01_sh01", "s01_sh02", "s02_sh01"]
    assert [r.name for r in p.character_refs("mira")] == ["a_sheet.png", "b_side.png"]
    assert len(p.style_refs()) == 1 and len(p.location_refs("lighthouse")) == 1
    assert p.previous_shot("s01_sh01") is None
    assert p.previous_shot("s02_sh01").id == "s01_sh02"


def test_load_missing_film_yaml(tmp_path):
    with pytest.raises(ProjectError, match="film.yaml"):
        Project.load(tmp_path)


def test_load_film_works_without_a_bible(make_project):
    # A project mid-way through a script breakdown (no style.yaml yet) must still let
    # a caller read just the film config, unlike Project.load which requires the bible.
    root = make_project()
    (root / "bible/style/style.yaml").unlink()
    film = load_film(root)
    assert film.title == "Test Film"
    with pytest.raises(ProjectError, match="style.yaml"):
        Project.load(root)


def test_load_missing_shots_yaml(make_project):
    # A project without a shot list is not a loadable project: only the breakdown's own
    # reads (rewrite_shots, the assembler) treat a missing shots.yaml as an empty list.
    root = make_project()
    (root / "shots.yaml").unlink()
    with pytest.raises(ProjectError, match="missing file.*shots.yaml"):
        Project.load(root)


def test_load_film_resolves_a_relative_root(make_project, tmp_path, monkeypatch):
    root = make_project()
    monkeypatch.chdir(tmp_path)
    film = load_film(root.relative_to(tmp_path))
    assert film.title == "Test Film"


def test_load_film_missing_file(tmp_path):
    with pytest.raises(ProjectError, match="film.yaml"):
        load_film(tmp_path)


def test_load_film_invalid_yaml(tmp_path):
    tmp_path.mkdir(exist_ok=True)
    (tmp_path / "film.yaml").write_text("title: [unterminated")
    with pytest.raises(ProjectError, match="invalid YAML"):
        load_film(tmp_path)


def test_save_shots_roundtrip_is_atomic(make_project):
    root = make_project()
    p = Project.load(root)
    p.shot("s01_sh01").status = Status.keyframe_ready
    p.save_shots()
    assert Project.load(root).shot("s01_sh01").status is Status.keyframe_ready
    assert not list(root.glob("*.tmp"))
    raw = yaml.safe_load((root / "shots.yaml").read_text())
    assert list(raw[0])[0] == "id"          # key order preserved
    assert raw[0]["status"] == "keyframe_ready"  # plain string, not a python tag


def test_take_numbering_counts_failed_takes(make_project):
    p = Project.load(make_project())
    assert p.next_take_id("s01_sh01", "keyframe") == "k001"
    p.write_take(TakeRecord(take_id="k001", shot_id="s01_sh01", outcome="failed", error="x"))
    assert p.next_take_id("s01_sh01", "keyframe") == "k002"
    assert p.next_take_id("s01_sh01", "video") == "v001"
    assert p.read_take("s01_sh01", "k001").error == "x"
    assert [t.take_id for t in p.list_takes("s01_sh01", "keyframe")] == ["k001"]


def test_take_numbering_uses_max_plus_one_after_deleting_a_take(make_project):
    p = Project.load(make_project())
    p.write_take(TakeRecord(take_id="k001", shot_id="s01_sh01", outcome="failed", error="x"))
    p.write_take(TakeRecord(take_id="k002", shot_id="s01_sh01", outcome="failed", error="x"))
    p.write_take(TakeRecord(take_id="k003", shot_id="s01_sh01", outcome="failed", error="x"))
    (p.take_dir("s01_sh01", "keyframe") / "k001.json").unlink()
    # counting files would say "2 files -> k003", reusing (and overwriting) the existing k003
    assert p.next_take_id("s01_sh01", "keyframe") == "k004"


def test_take_numbering_accounts_for_orphan_media_without_sidecar(make_project):
    p = Project.load(make_project())
    # simulates a job interrupted after the media was written but before the sidecar JSON
    (p.take_dir("s01_sh01", "keyframe") / "k005.png").write_bytes(b"x")
    assert p.next_take_id("s01_sh01", "keyframe") == "k006"
    d = p.take_dir("s01_sh01", "video")
    (d / "v003.mp4").write_bytes(b"x")
    (d / "v003_last.png").write_bytes(b"x")
    assert p.next_take_id("s01_sh01", "video") == "v004"


def test_second_process_approval_survives_a_concurrent_stale_write(make_project):
    # Reproduces I-1: two processes (here, two separately-loaded Project objects on the same
    # folder) must not clobber each other's shots.yaml writes. Process B approves a take;
    # process A (which never saw that write) then marks an unrelated shot ready. B's approval
    # must survive A's write.
    root = make_project()
    proc_a = Project.load(root)
    proc_b = Project.load(root)

    d = proc_b.take_dir("s01_sh01", "keyframe")
    (d / "k001.png").write_bytes(b"x")
    proc_b.write_take(TakeRecord(take_id="k001", shot_id="s01_sh01", outcome="ok", file="k001.png"))
    approve(proc_b, "s01_sh01", "k001")
    assert proc_b.shot("s01_sh01").status is Status.keyframe_approved

    # proc_a is stale: it has no idea proc_b just approved s01_sh01. It now updates a
    # *different* shot via the normal batch code path.
    mark_keyframe_ready(proc_a, "s01_sh02")

    reloaded = Project.load(root)
    assert reloaded.shot("s01_sh01").status is Status.keyframe_approved
    assert reloaded.shot("s01_sh01").approved.keyframe == "k001"
    assert reloaded.shot("s01_sh02").status is Status.keyframe_ready


def test_update_shot_refreshes_in_memory_shots_and_rejects_unknown_shot(make_project):
    root = make_project()
    p = Project.load(root)

    def bump(shot):
        shot.camera = "close-up"

    updated = p.update_shot("s01_sh01", bump)
    assert updated.camera == "close-up"
    assert p.shot("s01_sh01").camera == "close-up"           # in-memory copy refreshed
    assert Project.load(root).shot("s01_sh01").camera == "close-up"

    with pytest.raises(ProjectError, match="unknown shot 'ghost'"):
        p.update_shot("ghost", bump)


def test_atomic_write_flushes_and_fsyncs_before_replace(tmp_path, monkeypatch):
    calls = []
    real_fsync = os.fsync

    def spy(fd):
        calls.append(fd)
        return real_fsync(fd)

    monkeypatch.setattr(os, "fsync", spy)
    target = tmp_path / "f.txt"
    atomic_write_text(target, "hello")
    assert calls, "os.fsync was not called before os.replace"
    assert target.read_text() == "hello"


def test_validate_clean_project(make_project):
    assert Project.load(make_project()).validate() == []


def test_validate_reports_problems(make_project):
    root = make_project()
    shots = yaml.safe_load((root / "shots.yaml").read_text())
    shots[0]["characters"] = ["ghost"]
    shots[0]["location"] = "moon"
    shots[0]["start_from"] = "previous_shot"
    shots[1]["id"] = "s01_sh01"
    shots[2]["approved"] = {"keyframe": "k009", "video": None}
    (root / "shots.yaml").write_text(yaml.safe_dump(shots, sort_keys=False))
    for f in (root / "bible/characters/tom/refs").iterdir():
        f.unlink()
    problems = "\n".join(Project.load(root).validate())
    assert "unknown character 'ghost'" in problems
    assert "unknown location 'moon'" in problems
    assert "first shot cannot start from previous_shot" in problems
    assert "duplicate shot id 's01_sh01'" in problems
    assert "character 'tom' has no reference images" in problems
    assert "approved keyframe take 'k009' is missing or failed" in problems


def test_split_export_problems_treats_missing_refs_as_warnings():
    problems = [
        "character 'tom' has no reference images in bible/characters/tom/refs — run acs film sheets draw tom",
        "shot s01_sh01: approved keyframe take 'k009' is missing or failed",
    ]
    blocking, warnings = split_export_problems(problems)
    assert blocking == ["shot s01_sh01: approved keyframe take 'k009' is missing or failed"]
    assert warnings == ["character 'tom' has no reference images in bible/characters/tom/refs — run acs film sheets draw tom"]


def test_split_export_problems_with_only_missing_refs():
    problems = ["character 'tom' has no reference images in bible/characters/tom/refs — run acs film sheets draw tom"]
    blocking, warnings = split_export_problems(problems)
    assert blocking == []
    assert warnings == problems


def test_validate_reports_missing_or_failed_end_frame_take(make_project):
    root = make_project()
    shots = yaml.safe_load((root / "shots.yaml").read_text())
    shots[0]["end_frame"] = "k009"
    (root / "shots.yaml").write_text(yaml.safe_dump(shots, sort_keys=False))
    p = Project.load(root)
    problems = "\n".join(p.validate())
    assert "shot s01_sh01: end_frame take 'k009' is missing or failed" in problems

    p.write_take(TakeRecord(take_id="k009", shot_id="s01_sh01", outcome="failed", error="boom"))
    problems = "\n".join(Project.load(root).validate())
    assert "shot s01_sh01: end_frame take 'k009' is missing or failed" in problems


def test_validate_reports_missing_approved_dialogue_take(make_project):
    root = make_project()
    shots = yaml.safe_load((root / "shots.yaml").read_text())
    shots[0]["approved"] = {"dialogue": "d001"}
    (root / "shots.yaml").write_text(yaml.safe_dump(shots, sort_keys=False))
    problems = "\n".join(Project.load(root).validate())
    assert "shot s01_sh01: approved dialogue take 'd001' is missing or failed" in problems


def test_validate_reports_failed_approved_dialogue_take(make_project):
    import json

    root = make_project()
    d = root / "takes/s01_sh01/dialogue"
    d.mkdir(parents=True)
    (d / "d001.json").write_text(json.dumps({
        "take_id": "d001", "shot_id": "s01_sh01", "outcome": "failed", "error": "boom",
        "speaker": "mira", "text": "Look at that.", "engine": "omnivoice",
    }))
    shots = yaml.safe_load((root / "shots.yaml").read_text())
    shots[0]["approved"] = {"dialogue": "d001"}
    (root / "shots.yaml").write_text(yaml.safe_dump(shots, sort_keys=False))
    problems = "\n".join(Project.load(root).validate())
    assert "shot s01_sh01: approved dialogue take 'd001' is missing or failed" in problems


def test_validate_clean_when_approved_dialogue_take_exists_and_ok(make_project):
    import json

    root = make_project()
    d = root / "takes/s01_sh01/dialogue"
    d.mkdir(parents=True)
    (d / "d001.wav").write_bytes(b"x")
    (d / "d001.json").write_text(json.dumps({
        "take_id": "d001", "shot_id": "s01_sh01", "outcome": "ok", "file": "d001.wav",
        "speaker": "mira", "text": "Look at that.", "engine": "omnivoice",
    }))
    shots = yaml.safe_load((root / "shots.yaml").read_text())
    shots[0]["approved"] = {"dialogue": "d001"}
    (root / "shots.yaml").write_text(yaml.safe_dump(shots, sort_keys=False))
    assert Project.load(root).validate() == []


def test_validate_reports_bad_dialogue_line(make_project):
    root = make_project()
    shots = yaml.safe_load((root / "shots.yaml").read_text())
    shots[0]["dialogue"] = "no colon here"
    (root / "shots.yaml").write_text(yaml.safe_dump(shots, sort_keys=False))
    problems = "\n".join(Project.load(root).validate())
    assert "shot s01_sh01: dialogue —" in problems
    assert "no colon here" in problems


def test_validate_reports_dialogue_speaker_not_a_character(make_project):
    root = make_project()
    shots = yaml.safe_load((root / "shots.yaml").read_text())
    shots[0]["dialogue"] = "Ghost: boo"
    (root / "shots.yaml").write_text(yaml.safe_dump(shots, sort_keys=False))
    problems = "\n".join(Project.load(root).validate())
    assert "shot s01_sh01: dialogue — speaker 'Ghost' is not a character" in problems


def test_validate_clean_with_a_good_dialogue_line(make_project):
    root = make_project()
    shots = yaml.safe_load((root / "shots.yaml").read_text())
    shots[0]["dialogue"] = "Mira: Look at that."
    (root / "shots.yaml").write_text(yaml.safe_dump(shots, sort_keys=False))
    assert Project.load(root).validate() == []


def test_validate_clean_when_end_frame_is_hold_or_an_existing_take(make_project):
    root = make_project()
    p = Project.load(root)
    d = p.take_dir("s01_sh01", "keyframe")
    (d / "k002.png").write_bytes(b"x")
    p.write_take(TakeRecord(take_id="k002", shot_id="s01_sh01", outcome="ok", file="k002.png"))

    shots = yaml.safe_load((root / "shots.yaml").read_text())
    shots[0]["end_frame"] = "k002"
    shots[1]["end_frame"] = "hold"
    (root / "shots.yaml").write_text(yaml.safe_dump(shots, sort_keys=False))
    assert Project.load(root).validate() == []


def test_list_takes_filters_sidecar_files_only(make_project):
    root = make_project()
    p = Project.load(root)

    # Create a valid sidecar
    d = p.take_dir("s01_sh01", "video")
    p.write_take(TakeRecord(take_id="v001", shot_id="s01_sh01", outcome="ok", file="v001.mp4"))

    # Add media and other files that should be ignored
    (d / "v001.mp4").write_bytes(b"x")
    (d / "v001_last.png").write_bytes(b"x")
    (d / "v001.review.json").write_text("{}")
    (d / "v001.frames").mkdir()
    (d / "v001.frames/f00_0.00s.jpg").write_bytes(b"x")

    # list_takes should return only the one sidecar
    takes = p.list_takes("s01_sh01", "video")
    assert len(takes) == 1
    assert takes[0].take_id == "v001"

    # next_take_id should skip all these and give v002
    assert p.next_take_id("s01_sh01", "video") == "v002"


def test_review_path(make_project):
    root = make_project()
    p = Project.load(root)
    review_path = p.review_path("s01_sh01", "k002")
    assert review_path.name == "k002.review.json"
    assert "s01_sh01/keyframe" in str(review_path)


def test_frames_dir(make_project):
    root = make_project()
    p = Project.load(root)
    frames_path = p.frames_dir("s01_sh01", "v001")
    assert frames_path.name == "v001.frames"
    assert "s01_sh01/video" in str(frames_path)


def test_shot_dialogue_round_trips_through_save_and_load(make_project):
    root = make_project()
    p = Project.load(root)
    p.shot("s01_sh01").dialogue = "MIRA: Look!"
    p.save_shots()
    reloaded = Project.load(root)
    assert reloaded.shot("s01_sh01").dialogue == "MIRA: Look!"
    assert reloaded.shot("s01_sh02").dialogue is None


def test_read_bible_missing_style_returns_none_but_project_load_still_raises(make_project):
    root = make_project()
    (root / "bible/style/style.yaml").unlink()

    style, characters, locations = read_bible(root)
    assert style is None
    assert set(characters) == {"mira", "tom"}
    assert set(locations) == {"lighthouse"}

    with pytest.raises(ProjectError, match="missing file.*style.yaml"):
        Project.load(root)


def test_read_bible_matches_project_load_when_style_present(make_project):
    root = make_project()
    style, characters, locations = read_bible(root)
    p = Project.load(root)
    assert style == p.style
    assert characters == p.characters
    assert locations == p.locations


def test_rewrite_shots_replaces_list_and_holds_the_lock(make_project):
    root = make_project()

    def replace(shots):
        assert [s.id for s in shots] == ["s01_sh01", "s01_sh02", "s02_sh01"]
        lock_path = root / ".shots.yaml.lock"
        with open(lock_path, "w") as probe:
            with pytest.raises(BlockingIOError):
                fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return [Shot(id="new_sh01", scene="s99", duration=2, action="A brand new shot")]

    result = rewrite_shots(root, replace)
    assert [s.id for s in result] == ["new_sh01"]
    assert [s.id for s in Project.load(root).shots] == ["new_sh01"]


def test_rewrite_shots_writes_nothing_when_fn_raises(make_project):
    root = make_project()
    before = (root / "shots.yaml").read_text()

    def boom(shots):
        raise ValueError("nope")

    with pytest.raises(ValueError, match="nope"):
        rewrite_shots(root, boom)
    assert (root / "shots.yaml").read_text() == before


def test_rewrite_shots_treats_missing_shots_yaml_as_empty(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    seen = []

    def capture(shots):
        seen.append(shots)
        return [Shot(id="s01_sh01", scene="s01", duration=2, action="x")]

    result = rewrite_shots(root, capture)
    assert seen == [[]]
    assert [s.id for s in result] == ["s01_sh01"]
    assert yaml.safe_load((root / "shots.yaml").read_text())[0]["id"] == "s01_sh01"


def test_location_warnings_for_used_locations_without_refs(make_project):
    import shutil
    root = make_project()
    shutil.rmtree(root / "bible/locations/lighthouse/refs")
    p = Project.load(root)
    assert p.location_warnings() == [
        "location 'lighthouse' has no reference image — run acs film sheets draw lighthouse"]
    assert not any("lighthouse" in x for x in p.validate())          # a warning, never a problem


def test_character_without_refs_names_the_sheets_command(make_project):
    import shutil
    root = make_project()
    shutil.rmtree(root / "bible/characters/tom/refs")
    problems = Project.load(root).validate()
    assert ("character 'tom' has no reference images in bible/characters/tom/refs — run acs film sheets draw tom"
            in problems)


def test_shared_id_hints_name_the_kind(make_project):
    import shutil
    import yaml
    root = make_project()
    shutil.rmtree(root / "bible/characters/tom/refs")
    shutil.rmtree(root / "bible/locations/lighthouse/refs")
    shutil.copytree(root / "bible/characters/tom", root / "bible/characters/lighthouse")
    (root / "bible/characters/lighthouse/character.yaml").write_text(
        (root / "bible/characters/tom/character.yaml").read_text().replace("tom", "lighthouse"))
    shots = yaml.safe_load((root / "shots.yaml").read_text())
    shots[0]["characters"] = ["lighthouse"]
    (root / "shots.yaml").write_text(yaml.safe_dump(shots))
    p = Project.load(root)
    assert any("has no reference images in" in x and "acs film sheets draw character:lighthouse" in x
               for x in p.validate())
    assert p.location_warnings() == [
        "location 'lighthouse' has no reference image — run acs film sheets draw location:lighthouse"]
