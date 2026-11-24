from pathlib import Path

import pytest
import yaml

from filmkit.breakdown.assemble import assemble
from filmkit.breakdown.draft import (
    CharacterDraft,
    LocationDraft,
    Outline,
    SceneDraft,
    ShotDraft,
    StyleDraft,
)
from filmkit.models import Status
from filmkit.project import Project, ProjectError
from filmkit.scaffold import init_project


def _blank(tmp_path: Path, name: str = "film") -> Path:
    root = tmp_path / name
    init_project(root, blank=True)
    return root


def _two_scene_outline(with_stubs: bool = True) -> Outline:
    return Outline(
        scenes=[
            SceneDraft(id="s01", heading="Home", location="home", script_span=(1, 5)),
            SceneDraft(id="s02", heading="Road", location="home", script_span=(6, 9)),
        ],
        characters=[CharacterDraft(id="hero", name="Hero", tokens="Hero, red coat")]
        if with_stubs
        else [],
        locations=[LocationDraft(id="home", name="Home", tokens="a small cottage")]
        if with_stubs
        else [],
    )


def _two_scene_shots() -> dict[str, list[ShotDraft]]:
    return {
        "s01": [
            ShotDraft(scene="s01", duration=3, characters=["hero"], location="home",
                      action="Hero opens the door", camera="wide", why="establish"),
            ShotDraft(scene="s01", duration=2, characters=["hero"], location="home",
                      action="Hero looks up", camera="close", dialogue="HERO: Finally.", why="beat"),
        ],
        "s02": [
            ShotDraft(scene="s02", duration=3, characters=["hero"], location="home",
                      action="Hero walks down the road", camera="tracking"),
        ],
    }


# ---------------------------------------------------------------------------
# Whole-film, blank project
# ---------------------------------------------------------------------------


def test_whole_film_assembles_ids_dialogue_and_stubs(tmp_path):
    root = _blank(tmp_path)
    outline = _two_scene_outline()
    shots_by_scene = _two_scene_shots()

    result = assemble(root, outline, shots_by_scene)

    assert result.written == ["s01_sh01", "s01_sh02", "s02_sh01"]
    assert result.kept == []
    assert result.removed == []
    assert result.new_characters == ["hero"]
    assert result.new_locations == ["home"]
    assert result.style_written is False  # init --blank already wrote a style.yaml

    raw = yaml.safe_load((root / "shots.yaml").read_text())
    assert [s["id"] for s in raw] == ["s01_sh01", "s01_sh02", "s02_sh01"]
    assert raw[0]["dialogue"] is None
    assert raw[1]["dialogue"] == "HERO: Finally."
    for s in raw:
        assert "why" not in s

    proj = Project.load(root)
    assert [s.id for s in proj.shots] == ["s01_sh01", "s01_sh02", "s02_sh01"]
    assert proj.shots[0].status is Status.planned

    hero_yaml = root / "bible/characters/hero/character.yaml"
    assert hero_yaml.exists()
    hero = yaml.safe_load(hero_yaml.read_text())
    assert hero == {"name": "Hero", "description": "", "tokens": "Hero, red coat"}
    assert (root / "bible/characters/hero/refs").is_dir()

    home_yaml = root / "bible/locations/home/location.yaml"
    assert home_yaml.exists()
    home = yaml.safe_load(home_yaml.read_text())
    assert home == {"name": "Home", "tokens": "a small cottage"}
    assert (root / "bible/locations/home/refs").is_dir()


def test_whole_film_refuses_when_shots_exist_and_writes_nothing(make_project):
    root = make_project()
    before = (root / "shots.yaml").read_text()
    outline = _two_scene_outline()
    shots_by_scene = _two_scene_shots()

    with pytest.raises(ProjectError, match=r"shots\.yaml already has 3 shot\(s\)"):
        assemble(root, outline, shots_by_scene)

    assert (root / "shots.yaml").read_text() == before
    assert not (root / "bible/characters/hero").exists()
    assert not (root / "bible/locations/home").exists()


def test_whole_film_assembles_when_there_is_no_shots_yaml_yet(tmp_path):
    root = _blank(tmp_path)
    (root / "shots.yaml").unlink()

    result = assemble(root, _two_scene_outline(), _two_scene_shots())

    assert result.written == ["s01_sh01", "s01_sh02", "s02_sh01"]
    raw = yaml.safe_load((root / "shots.yaml").read_text())
    assert [s["id"] for s in raw] == ["s01_sh01", "s01_sh02", "s02_sh01"]


def test_first_shot_previous_shot_is_reset_to_keyframe(tmp_path):
    root = _blank(tmp_path)
    outline = _two_scene_outline()
    shots_by_scene = _two_scene_shots()
    # A misbehaving drafter marks the very first shot of the whole film as a
    # continuation shot; assemble must not let that reach shots.yaml.
    shots_by_scene["s01"][0] = shots_by_scene["s01"][0].model_copy(
        update={"start_from": "previous_shot"}
    )

    assemble(root, outline, shots_by_scene)

    raw = yaml.safe_load((root / "shots.yaml").read_text())
    assert raw[0]["id"] == "s01_sh01"
    assert raw[0]["start_from"] == "keyframe"


def test_undefined_id_raises_and_writes_nothing(tmp_path):
    root = _blank(tmp_path)
    outline = _two_scene_outline(with_stubs=False)  # no "hero" or "home" stub anywhere
    shots_by_scene = _two_scene_shots()

    with pytest.raises(ProjectError):
        assemble(root, outline, shots_by_scene)

    assert not (root / "shots.yaml").exists() or yaml.safe_load((root / "shots.yaml").read_text()) in (None, [])
    assert not (root / "bible/characters").exists() or list((root / "bible/characters").iterdir()) == []
    assert not (root / "bible/locations").exists() or list((root / "bible/locations").iterdir()) == []


def test_whole_film_scene_with_no_shots_raises_and_writes_nothing(tmp_path):
    root = _blank(tmp_path)
    outline = _two_scene_outline()
    shots_by_scene = _two_scene_shots()
    shots_by_scene["s02"] = []  # a scene in the outline with nothing drafted for it

    with pytest.raises(ProjectError):
        assemble(root, outline, shots_by_scene)

    assert yaml.safe_load((root / "shots.yaml").read_text()) in (None, [])
    assert not (root / "bible/characters/hero").exists()
    assert not (root / "bible/locations/home").exists()


def test_whole_film_malformed_shots_yaml_raises_and_writes_no_stubs(tmp_path):
    root = _blank(tmp_path)
    (root / "shots.yaml").write_text("not: valid: yaml: [")
    outline = _two_scene_outline()
    shots_by_scene = _two_scene_shots()

    with pytest.raises(ProjectError):
        assemble(root, outline, shots_by_scene)

    assert not (root / "bible/characters/hero").exists()
    assert not (root / "bible/locations/home").exists()


# ---------------------------------------------------------------------------
# Scene redo
# ---------------------------------------------------------------------------


def _touch_take_sidecar(root: Path, shot_id: str, take_id: str = "k001", kind: str = "keyframe") -> None:
    d = root / "takes" / shot_id / kind
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{take_id}.json").write_text("{}")


def _one_scene_redo(scene_id: str = "s01") -> tuple[Outline, dict[str, list[ShotDraft]]]:
    outline = Outline(
        scenes=[SceneDraft(id=scene_id, heading="Home", location="lighthouse", script_span=(1, 5))],
    )
    shots_by_scene = {
        scene_id: [
            ShotDraft(scene=scene_id, duration=3, characters=["mira"], location="lighthouse",
                      action="Mira waves goodbye", camera="medium"),
        ]
    }
    return outline, shots_by_scene


def _edit_shots(root: Path, edits: dict[str, dict]) -> None:
    shots = yaml.safe_load((root / "shots.yaml").read_text())
    for s in shots:
        s.update(edits.get(s["id"], {}))
    (root / "shots.yaml").write_text(yaml.safe_dump(shots, sort_keys=False))


def test_scene_redo_keeps_shots_with_takes_and_numbers_after_them(make_project):
    root = make_project()
    _touch_take_sidecar(root, "s01_sh01")  # protected: has a take sidecar
    # s01_sh02 stays status=planned, no takes -> unprotected

    outline = Outline(
        scenes=[SceneDraft(id="s01", heading="Home", location="lighthouse", script_span=(1, 5))],
    )
    shots_by_scene = {
        "s01": [
            ShotDraft(scene="s01", duration=3, characters=["mira"], location="lighthouse",
                      action="Mira waves goodbye", camera="medium"),
        ]
    }

    before_s02 = Project.load(root).shot("s02_sh01").model_dump(mode="json")
    before_s01_sh01 = Project.load(root).shot("s01_sh01").model_dump(mode="json")

    result = assemble(root, outline, shots_by_scene, only_scene="s01")

    assert result.kept == ["s01_sh01"]
    assert result.removed == ["s01_sh02"]
    assert result.written == ["s01_sh03"]

    raw = yaml.safe_load((root / "shots.yaml").read_text())
    assert [s["id"] for s in raw] == ["s01_sh01", "s01_sh03", "s02_sh01"]
    after_s02 = Project.load(root).shot("s02_sh01").model_dump(mode="json")
    assert after_s02 == before_s02  # other scene untouched (same fields/values, same order in the list)
    after_s01_sh01 = Project.load(root).shot("s01_sh01").model_dump(mode="json")
    assert after_s01_sh01 == before_s01_sh01  # the kept shot itself is untouched


def test_scene_redo_with_no_existing_shots_inserts_in_scene_order(make_project):
    root = make_project()
    # Rename the project's s02 scene to s03, leaving a gap at s02.
    shots = yaml.safe_load((root / "shots.yaml").read_text())
    for s in shots:
        if s["scene"] == "s02":
            s["scene"] = "s03"
            s["id"] = s["id"].replace("s02_", "s03_")
    (root / "shots.yaml").write_text(yaml.safe_dump(shots, sort_keys=False))

    outline = Outline(
        scenes=[SceneDraft(id="s02", heading="Hall", location="lighthouse", script_span=(1, 5))],
    )
    shots_by_scene = {
        "s02": [
            ShotDraft(scene="s02", duration=3, characters=["mira"], location="lighthouse",
                      action="Mira crosses the hall", camera="wide"),
        ]
    }

    result = assemble(root, outline, shots_by_scene, only_scene="s02")

    assert result.kept == []
    assert result.removed == []
    assert result.written == ["s02_sh01"]

    raw = yaml.safe_load((root / "shots.yaml").read_text())
    assert [s["id"] for s in raw] == ["s01_sh01", "s01_sh02", "s02_sh01", "s03_sh01"]


def test_scene_redo_unknown_scene_raises(make_project):
    root = make_project()
    outline = Outline(scenes=[])
    with pytest.raises(ProjectError):
        assemble(root, outline, {}, only_scene="s01")


def test_scene_redo_empty_draft_list_raises(make_project):
    root = make_project()
    before = (root / "shots.yaml").read_text()
    outline = Outline(scenes=[SceneDraft(id="s01", heading="Home", script_span=(1, 5))])

    with pytest.raises(ProjectError):
        assemble(root, outline, {"s01": []}, only_scene="s01")

    assert (root / "shots.yaml").read_text() == before


def _set_status(root: Path, shot_id: str, status: str) -> None:
    shots = yaml.safe_load((root / "shots.yaml").read_text())
    for s in shots:
        if s["id"] == shot_id:
            s["status"] = status
    (root / "shots.yaml").write_text(yaml.safe_dump(shots, sort_keys=False))


def test_scene_redo_protects_by_status_even_without_takes(make_project):
    root = make_project()
    _set_status(root, "s01_sh01", "keyframe_approved")  # protected: past planned, no takes
    # s01_sh02 stays status=planned, no takes -> unprotected

    outline = Outline(
        scenes=[SceneDraft(id="s01", heading="Home", location="lighthouse", script_span=(1, 5))],
    )
    shots_by_scene = {
        "s01": [
            ShotDraft(scene="s01", duration=3, characters=["mira"], location="lighthouse",
                      action="Mira waves goodbye", camera="medium"),
        ]
    }

    before = Project.load(root).shot("s01_sh01").model_dump(mode="json")

    result = assemble(root, outline, shots_by_scene, only_scene="s01")

    assert result.kept == ["s01_sh01"]
    assert result.removed == ["s01_sh02"]

    after = Project.load(root).shot("s01_sh01").model_dump(mode="json")
    assert after == before


def test_scene_redo_duplicate_shot_id_in_current_list_raises(make_project):
    root = make_project()
    shots = yaml.safe_load((root / "shots.yaml").read_text())
    # Duplicate "s01_sh02": first approved, second planned.
    dup = dict(shots[1])
    dup["status"] = "approved"
    shots.insert(1, dup)
    shots[2]["status"] = "planned"
    (root / "shots.yaml").write_text(yaml.safe_dump(shots, sort_keys=False))
    before = (root / "shots.yaml").read_text()

    outline = Outline(
        scenes=[SceneDraft(id="s01", heading="Home", location="lighthouse", script_span=(1, 5))],
    )
    shots_by_scene = {
        "s01": [
            ShotDraft(scene="s01", duration=3, characters=["mira"], location="lighthouse",
                      action="Mira waves goodbye", camera="medium"),
        ]
    }

    with pytest.raises(ProjectError, match="s01_sh02"):
        assemble(root, outline, shots_by_scene, only_scene="s01")

    assert (root / "shots.yaml").read_text() == before


def test_scene_redo_duplicate_shot_id_writes_no_new_stub(make_project):
    root = make_project()
    shots = yaml.safe_load((root / "shots.yaml").read_text())
    # Duplicate "s01_sh02": first approved, second planned.
    dup = dict(shots[1])
    dup["status"] = "approved"
    shots.insert(1, dup)
    shots[2]["status"] = "planned"
    (root / "shots.yaml").write_text(yaml.safe_dump(shots, sort_keys=False))
    before = (root / "shots.yaml").read_text()

    outline = Outline(
        scenes=[SceneDraft(id="s01", heading="Home", location="lighthouse", script_span=(1, 5))],
        characters=[CharacterDraft(id="newchar", name="New Char", tokens="tok")],
    )
    shots_by_scene = {
        "s01": [
            ShotDraft(scene="s01", duration=3, characters=["newchar"], location="lighthouse",
                      action="A new character waves", camera="medium"),
        ]
    }

    with pytest.raises(ProjectError, match="s01_sh02"):
        assemble(root, outline, shots_by_scene, only_scene="s01")

    assert (root / "shots.yaml").read_text() == before
    assert not (root / "bible/characters/newchar").exists()


def test_scene_redo_malformed_shots_yaml_writes_no_stub(make_project):
    root = make_project()
    (root / "shots.yaml").write_text("not: valid: yaml: [")

    outline = Outline(
        scenes=[SceneDraft(id="s01", heading="Home", location="lighthouse", script_span=(1, 5))],
        characters=[CharacterDraft(id="newchar", name="New Char", tokens="tok")],
    )
    shots_by_scene = {
        "s01": [
            ShotDraft(scene="s01", duration=3, characters=["newchar"], location="lighthouse",
                      action="A new character waves", camera="medium"),
        ]
    }

    with pytest.raises(ProjectError):
        assemble(root, outline, shots_by_scene, only_scene="s01")

    assert not (root / "bible/characters/newchar").exists()


def test_scene_redo_keeps_an_unprotected_shot_a_protected_shot_continues_from(make_project):
    root = make_project()
    # s01_sh02 continues straight out of s01_sh01 and already has a video take, so
    # replacing s01_sh01 (planned, no takes) would orphan that chain.
    _edit_shots(root, {"s01_sh02": {"start_from": "previous_shot"}})
    _touch_take_sidecar(root, "s01_sh02", take_id="v001", kind="video")

    outline, shots_by_scene = _one_scene_redo()

    result = assemble(root, outline, shots_by_scene, only_scene="s01")

    assert result.kept == ["s01_sh01", "s01_sh02"]
    assert result.removed == []
    assert result.written == ["s01_sh03"]

    raw = yaml.safe_load((root / "shots.yaml").read_text())
    assert [s["id"] for s in raw] == ["s01_sh01", "s01_sh02", "s01_sh03", "s02_sh01"]


def test_scene_redo_refuses_a_final_list_that_starts_from_a_missing_shot(make_project):
    root = make_project()
    # A hand-made list whose very first shot continues from a predecessor it hasn't
    # got, and is protected, so the redo cannot repair it by replacing it.
    _edit_shots(root, {"s01_sh01": {"start_from": "previous_shot", "status": "approved"}})
    before = (root / "shots.yaml").read_text()

    outline, shots_by_scene = _one_scene_redo()

    with pytest.raises(ProjectError, match="s01_sh01"):
        assemble(root, outline, shots_by_scene, only_scene="s01")

    assert (root / "shots.yaml").read_text() == before


# ---------------------------------------------------------------------------
# Bible safety: existing files are never touched
# ---------------------------------------------------------------------------


def test_existing_character_file_is_byte_identical_after_wrong_stub(tmp_path):
    root = _blank(tmp_path)
    hero_dir = root / "bible/characters/hero"
    hero_dir.mkdir(parents=True)
    original = yaml.safe_dump({"name": "Hero", "description": "", "tokens": "original tokens"})
    (hero_dir / "character.yaml").write_text(original)

    outline = Outline(
        scenes=[SceneDraft(id="s01", heading="Home", location="home", script_span=(1, 5))],
        characters=[CharacterDraft(id="hero", name="Wrong Name", tokens="wrong tokens")],
        locations=[LocationDraft(id="home", name="Home", tokens="a cottage")],
    )
    shots_by_scene = {
        "s01": [
            ShotDraft(scene="s01", duration=3, characters=["hero"], location="home",
                      action="Hero waves", camera="wide"),
        ]
    }

    result = assemble(root, outline, shots_by_scene)

    assert (hero_dir / "character.yaml").read_text() == original
    assert "hero" not in result.new_characters
    assert result.new_locations == ["home"]


def test_outline_stub_ids_are_deduped_first_wins(tmp_path):
    root = _blank(tmp_path)
    outline = Outline(
        scenes=[SceneDraft(id="s01", heading="Home", location="home", script_span=(1, 5))],
        characters=[
            CharacterDraft(id="hero", name="Hero First", tokens="first tokens"),
            CharacterDraft(id="hero", name="Hero Second", tokens="second tokens"),
        ],
        locations=[
            LocationDraft(id="home", name="Home First", tokens="first tokens"),
            LocationDraft(id="home", name="Home Second", tokens="second tokens"),
        ],
    )
    shots_by_scene = {
        "s01": [
            ShotDraft(scene="s01", duration=3, characters=["hero"], location="home",
                      action="Hero waves", camera="wide"),
        ]
    }

    result = assemble(root, outline, shots_by_scene)

    assert result.new_characters == ["hero"]
    assert result.new_locations == ["home"]

    hero = yaml.safe_load((root / "bible/characters/hero/character.yaml").read_text())
    assert hero["name"] == "Hero First"
    home = yaml.safe_load((root / "bible/locations/home/location.yaml").read_text())
    assert home["name"] == "Home First"


# ---------------------------------------------------------------------------
# Style stub
# ---------------------------------------------------------------------------


def test_style_written_only_when_absent(tmp_path):
    root = _blank(tmp_path)
    (root / "bible/style/style.yaml").unlink()

    outline = Outline(
        scenes=[SceneDraft(id="s01", heading="Home", location="home", script_span=(1, 5))],
        locations=[LocationDraft(id="home", name="Home", tokens="a cottage")],
        style=StyleDraft(preamble="hand-drawn 2D animation", reminder="2D animation"),
    )
    shots_by_scene = {
        "s01": [
            ShotDraft(scene="s01", duration=3, location="home", action="An establishing shot",
                      camera="wide"),
        ]
    }

    result = assemble(root, outline, shots_by_scene)
    assert result.style_written is True

    style_yaml = root / "bible/style/style.yaml"
    assert style_yaml.exists()
    style = yaml.safe_load(style_yaml.read_text())
    assert style == {"preamble": "hand-drawn 2D animation", "negative": "", "reminder": "2D animation"}


def test_existing_style_is_never_overwritten(make_project):
    root = make_project()
    style_yaml = root / "bible/style/style.yaml"
    original = style_yaml.read_text()

    outline = Outline(
        scenes=[SceneDraft(id="s01", heading="Home", location="lighthouse", script_span=(1, 5))],
        style=StyleDraft(preamble="a completely different style"),
    )
    shots_by_scene = {
        "s01": [
            ShotDraft(scene="s01", duration=3, characters=["mira"], location="lighthouse",
                      action="Mira exits", camera="wide"),
        ]
    }

    result = assemble(root, outline, shots_by_scene, only_scene="s01")

    assert result.style_written is False
    assert style_yaml.read_text() == original
