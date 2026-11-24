import httpx
import pytest
import yaml
from typer.testing import CliRunner

from acs.cli import app
from filmkit.project import Project, ProjectError, load_film
from storykit.project import StoryError, StoryProject

runner = CliRunner()


def _story(tmp_path, text):
    d = tmp_path / "s"
    d.mkdir()
    (d / "story.yaml").write_text(text)
    return d


def test_unquoted_aspect_16_9(tmp_path):
    assert StoryProject.load(_story(tmp_path, "title: T\naspect: 16:9\n")).story.aspect == "16:9"
    d = tmp_path / "t"
    d.mkdir()
    (d / "story.yaml").write_text("title: T\naspect: 9:16\n")
    assert StoryProject.load(d).story.aspect == "9:16"


def test_bad_aspect_plain(tmp_path):
    with pytest.raises(StoryError) as e:
        StoryProject.load(_story(tmp_path, 'title: T\naspect: "4:3"\n'))
    text = str(e.value)
    assert "story.yaml: aspect: must be one of: 16:9, 9:16" in text
    assert "pydantic" not in text and "validation error" not in text


def test_film_yaml_plain(tmp_path):
    (tmp_path / "film.yaml").write_text(yaml.safe_dump({"title": "F", "fps": "fast", "keyframe_template": "k", "video_template": "v"}))
    with pytest.raises(ProjectError) as e:
        load_film(tmp_path)
    text = str(e.value)
    assert "film.yaml: fps:" in text
    assert "https://" not in text and "validation error" not in text
    assert len(text.splitlines()) == 1


def test_outside_project_message(tmp_path):
    r = runner.invoke(app, ["story", "status", "-p", str(tmp_path)])
    assert r.exit_code == 2
    assert "No story here. Run it inside a story folder or pass -p FOLDER." in r.output
    r = runner.invoke(app, ["film", "status", "-p", str(tmp_path)])
    assert r.exit_code == 2
    assert "No film here. Run it inside a film folder or pass -p FOLDER." in r.output


def test_comfy_down_said_once_names_story_yaml(tmp_path, monkeypatch):
    import filmkit.comfy.client as client_mod

    def refuse(request):
        raise httpx.ConnectError("refused")
    real = client_mod.ComfyClient.__init__

    def init(self, *a, **kw):
        kw["transport"] = httpx.MockTransport(refuse)
        real(self, *a, **kw)
    monkeypatch.setattr(client_mod.ComfyClient, "__init__", init)
    for v in ("FILMKIT_FAKE", "ACS_FAKE"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("ACS_FAKE_BRAIN", "1")
    monkeypatch.setenv("ACS_FAKE_VOICE", "1")
    d = tmp_path / "S"
    src = tmp_path / "src.md"
    src.write_text("# T\n\n## One\n\n[1452 — X]\n\nThe fortress rose. It cut the strait.\n", encoding="utf-8")
    assert runner.invoke(app, ["story", "new", str(d), "--script", str(src), "--title", "T"]).exit_code == 0
    assert runner.invoke(app, ["story", "board", "-p", str(d)]).exit_code == 0
    r = runner.invoke(app, ["story", "images", "-p", str(d)])
    assert r.exit_code == 2
    assert r.output.count("is not reachable") == 1
    assert "story.yaml" in " ".join(r.output.split()) and "film.yaml" not in r.output


def test_voice_yaml_plain(tmp_path):
    from filmkit.audio.voices import load_voice_at
    (tmp_path / "voice.yaml").write_text("source: nonsense\n")
    with pytest.raises(ProjectError) as e:
        load_voice_at(tmp_path)
    text = str(e.value)
    assert "voice.yaml: source:" in text
    assert "pydantic" not in text and "validation error" not in text and "https://" not in text


def test_studio_story_inputs_plain(tmp_path):
    from studio.story_inputs import inputs_view
    d = _story(tmp_path, 'title: T\naspect: "4:3"\n')
    with pytest.raises(StoryError) as e:
        inputs_view(d, busy=False)
    text = str(e.value)
    assert "story.yaml: aspect: must be one of: 16:9, 9:16" in text
    assert "pydantic" not in text and "validation error" not in text
