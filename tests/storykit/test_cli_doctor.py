import yaml
from typer.testing import CliRunner

from storykit.cli import app
from storykit.scaffold import new_story


def test_storykit_doctor(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path))
    root = new_story(tmp_path / "s", title="S", topic="t", script=None, aspect="16:9", minutes=1, style="")
    data = yaml.safe_load((root / "story.yaml").read_text())
    data["comfy_url"] = "http://127.0.0.1:9"
    data["voice"]["url"] = "http://127.0.0.1:9"
    (root / "story.yaml").write_text(yaml.safe_dump(data))
    r = CliRunner().invoke(app, ["doctor", "-p", str(root)])
    assert r.exit_code == 1 and "VoiceStudio" in r.output and "Stable Audio" in r.output
