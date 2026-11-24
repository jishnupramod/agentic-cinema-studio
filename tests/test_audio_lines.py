import pytest

from filmkit.audio.lines import DialogueLine, LineProblem, parse_dialogue, resolve_speaker, shot_line
from filmkit.models import Character
from filmkit.project import Project


def test_parse_dialogue_simple_line():
    assert parse_dialogue("NILA: It will reach the sea.") == ("NILA", "It will reach the sea.", None)


def test_parse_dialogue_leading_parenthetical_is_delivery():
    assert parse_dialogue("APPA: (softly) The sea is very far, kanna.") == (
        "APPA", "The sea is very far, kanna.", "softly")


def test_parse_dialogue_mid_sentence_parenthetical_is_stripped():
    assert parse_dialogue("MIRA: Wait (beat) what?") == ("MIRA", "Wait what?", None)


def test_parse_dialogue_no_colon_raises():
    with pytest.raises(LineProblem):
        parse_dialogue("no colon here")


def test_parse_dialogue_blank_text_raises():
    with pytest.raises(LineProblem):
        parse_dialogue("NILA:   ")


def test_resolve_speaker_by_id():
    chars = {"nila": Character(name="Nila", tokens="x"), "appa": Character(name="Appa", tokens="y")}
    assert resolve_speaker("nila", chars, ["nila", "appa"]) == "nila"


def test_resolve_speaker_by_name_with_space_and_hyphen_variants():
    chars = {"old_tom": Character(name="Old Tom", tokens="x")}
    assert resolve_speaker("Old Tom", chars, ["old_tom"]) == "old_tom"
    assert resolve_speaker("old-tom", chars, ["old_tom"]) == "old_tom"
    assert resolve_speaker("OLD_TOM", chars, ["old_tom"]) == "old_tom"


def test_resolve_speaker_not_a_character_raises():
    chars = {"nila": Character(name="Nila", tokens="x")}
    with pytest.raises(LineProblem, match="is not a character"):
        resolve_speaker("ghost", chars, ["nila"])


def test_resolve_speaker_not_on_shot_raises():
    chars = {"nila": Character(name="Nila", tokens="x"), "appa": Character(name="Appa", tokens="y")}
    with pytest.raises(LineProblem, match="is not in this shot's characters"):
        resolve_speaker("appa", chars, ["nila"])


def test_shot_line_returns_none_when_no_dialogue(make_project):
    p = Project.load(make_project())
    assert shot_line(p, p.shot("s01_sh01")) is None


def test_shot_line_parses_and_resolves_speaker(make_project):
    root = make_project()
    p = Project.load(root)
    p.update_shot("s01_sh01", lambda s: setattr(s, "dialogue", "Mira: Look at that."))
    p = Project.load(root)
    line = shot_line(p, p.shot("s01_sh01"))
    assert line == DialogueLine(speaker_label="Mira", speaker_id="mira", text="Look at that.", delivery=None)


def test_shot_line_raises_for_speaker_not_a_character(make_project):
    root = make_project()
    p = Project.load(root)
    p.update_shot("s01_sh01", lambda s: setattr(s, "dialogue", "Ghost: boo"))
    p = Project.load(root)
    with pytest.raises(LineProblem, match="is not a character"):
        shot_line(p, p.shot("s01_sh01"))


def test_shot_line_raises_for_speaker_not_on_shot(make_project):
    root = make_project()
    p = Project.load(root)
    # s01_sh01's characters are only ["mira"]; "tom" is a project character but not on this shot.
    p.update_shot("s01_sh01", lambda s: setattr(s, "dialogue", "Tom: Hello."))
    p = Project.load(root)
    with pytest.raises(LineProblem, match="is not in this shot's characters"):
        shot_line(p, p.shot("s01_sh01"))
