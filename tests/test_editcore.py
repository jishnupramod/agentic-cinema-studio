import pydantic
import pytest

from filmkit import editcore as ec
from filmkit.models import Shot


def test_get_and_set_path_with_one_based_lists():
    data = {"lines": [{"text": "a"}, {"text": "b"}], "x": {"y": 1}}
    assert ec.get_path(data, "lines.2.text") == "b"
    assert ec.get_path(data, "x.y") == 1
    assert ec.get_path(data, "nope") is None
    ec.set_path(data, "lines.1.text", "z")
    ec.set_path(data, "x.y", 2)
    assert data["lines"][0]["text"] == "z" and data["x"]["y"] == 2


def test_apply_patch_sets_and_reports_changes_in_order():
    data = {"a": 1, "b": 2, "c": 3}
    assert ec.apply_patch(data, {"c": 3, "b": 5, "a": 9}, {"c": 3, "b": 2, "a": 1}) == ["b", "a"]
    assert data == {"a": 9, "b": 5, "c": 3}


def test_apply_patch_conflict_lists_every_path_and_changes_nothing():
    data = {"a": 1, "b": 2}
    with pytest.raises(ec.EditConflict) as e:
        ec.apply_patch(data, {"a": 5, "b": 6}, {"a": 1, "b": 99})
    assert e.value.current == {"a": 1, "b": 2}
    assert str(e.value) == "changed on disk since you opened it"
    assert data == {"a": 1, "b": 2}


def test_apply_patch_noop():
    data = {"a": 1}
    assert ec.apply_patch(data, {"a": 1}, {"a": 1}) == []


def test_check_request():
    ec.check_request({"a": 1}, {"a": 1}, ["a", "b"])
    with pytest.raises(ec.EditInvalid) as e:
        ec.check_request({"status": "x"}, {"status": "y"}, ["a"])
    assert e.value.fields == {"status": "can't be edited"}
    with pytest.raises(ec.EditInvalid) as e:
        ec.check_request({"a": 1}, {"b": 1}, ["a", "b"])
    assert e.value.fields == {"expect": "must name exactly the fields being set"}
    with pytest.raises(ec.EditInvalid) as e:
        ec.check_request({"a": "x" * 4001}, {"a": ""}, ["a"])
    assert e.value.fields == {"a": "is longer than 4000 characters"}
    assert str(e.value) == "a: is longer than 4000 characters"


def test_effects_wording():
    before = {"s01: keyframe": "r1", "s02: video": "r2"}
    after = {"s01: keyframe": "r1", "s03: keyframe": "action or camera changed", "s01: dialogue": "line changed"}
    assert ec.effects(before, after) == [
        "s01: dialogue is now stale (line changed)", "s03: keyframe is now stale (action or camera changed)",
        "s02: video is fresh again"]


def test_read_mapping_errors(tmp_path):
    bad = tmp_path / "a.yaml"
    bad.write_text("a: [1\n")
    with pytest.raises(ec.EditBroken) as e:
        ec.read_mapping(bad)
    assert str(e.value).startswith("fix a.yaml first: ")
    bad.write_text("- 1\n")
    with pytest.raises(ec.EditBroken):
        ec.read_mapping(bad)
    with pytest.raises(ec.EditBroken):
        ec.read_mapping(tmp_path / "missing.yaml")
    ec.write_mapping(bad, {"é": 1, "b": [2]})
    assert ec.read_mapping(bad) == {"é": 1, "b": [2]}


def test_field_errors():
    with pytest.raises(pydantic.ValidationError) as e:
        Shot.model_validate({"id": "s", "scene": "s", "duration": 0, "action": "x", "characters": [1]})
    out = ec.field_errors(e.value)
    assert set(out) == {"duration", "characters.0"}
    assert set(ec.field_errors(e.value, line_base=1)) == {"duration", "characters.1"}
    assert set(ec.field_errors(e.value, prefix="shot")) == {"shot.duration", "shot.characters.0"}
