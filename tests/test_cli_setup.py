from typer.testing import CliRunner

from filmkit.cli import app
from filmkit.settings import MachineSettings, save_settings

runner = CliRunner()


def test_setup_models_needs_a_folder(monkeypatch):
    monkeypatch.setenv("FILMKIT_FAKE_SETUP", "1")
    r = runner.invoke(app, ["setup", "models"])
    assert r.exit_code == 1
    assert r.output.strip().splitlines()[-1].startswith("set the models folder first")


def test_setup_models_fake_uses_saved_folder(tmp_path, monkeypatch):
    monkeypatch.setenv("FILMKIT_FAKE_SETUP", "1")
    save_settings(MachineSettings(models_dir=str(tmp_path)))
    r = runner.invoke(app, ["setup", "models", "--template", "qwen_edit_2511_lightning_2x"])
    assert r.exit_code == 0, r.output
    assert (tmp_path / "upscale_models" / "RealESRGAN_x2.pth").is_file()


def test_setup_models_dir_flag_and_project_templates(tmp_path, monkeypatch):
    monkeypatch.setenv("FILMKIT_FAKE_SETUP", "1")
    proj = tmp_path / "film"
    (proj / "workflows").mkdir(parents=True)
    (proj / "workflows" / "mine.json").write_text("{}")
    (proj / "workflows" / "mine.manifest.yaml").write_text(
        "kind: image\nworkflow: mine.json\nrequires:\n  models:\n"
        "    - {node: X, input: y, file: m.bin, folder: checkpoints, source: {repo: a/b, path: m.bin, bytes: 5}}\n")
    r = runner.invoke(app, ["setup", "models", "--template", "mine", "--dir", str(tmp_path / "m"), "-p", str(proj)])
    assert r.exit_code == 0, r.output
    assert (tmp_path / "m" / "checkpoints" / "m.bin").is_file()


def test_setup_unknown_template_fails(tmp_path, monkeypatch):
    monkeypatch.setenv("FILMKIT_FAKE_SETUP", "1")
    r = runner.invoke(app, ["setup", "models", "--template", "nope", "--dir", str(tmp_path)])
    assert r.exit_code == 1 and "nope" in r.output.strip().splitlines()[-1]


def test_setup_stable_audio_and_ffmpeg_fake(tmp_path, monkeypatch):
    monkeypatch.setenv("FILMKIT_FAKE_SETUP", "1")
    r = runner.invoke(app, ["setup", "stable-audio", "--dir", str(tmp_path / "sa")])
    assert r.exit_code == 0, r.output
    assert (tmp_path / "sa" / ".venv" / "bin" / "stable-audio").is_file()
    r = runner.invoke(app, ["setup", "ffmpeg"])
    assert r.exit_code == 0 and "brew install ffmpeg (fake)" in r.output


def test_setup_voice_fake(tmp_path, monkeypatch):
    monkeypatch.setenv("FILMKIT_FAKE_SETUP", "1")
    r = runner.invoke(app, ["setup", "voice", "--dir", str(tmp_path / "rt")])
    assert r.exit_code == 0 and "Voice runtime ready" in r.output, r.output
    assert (tmp_path / "rt" / ".venv" / "bin" / "python").is_file()


def test_doctor_machine_and_film(tmp_path, monkeypatch):
    from filmkit import doctor
    from filmkit.scaffold import init_project
    monkeypatch.setenv("PATH", str(tmp_path))                         # no tools at all
    monkeypatch.setattr(doctor, "MACHINE_COMFY_URL", "http://127.0.0.1:9")
    r = runner.invoke(app, ["doctor"])
    assert r.exit_code == 1 and "ffmpeg" in r.output and "missing" in r.output
    init_project(tmp_path / "f", "F", blank=True)
    import yaml
    cfg = yaml.safe_load((tmp_path / "f" / "film.yaml").read_text())
    cfg["comfy_url"] = "http://127.0.0.1:9"
    cfg["audio"]["url"] = "http://127.0.0.1:9"
    (tmp_path / "f" / "film.yaml").write_text(yaml.safe_dump(cfg))
    r = runner.invoke(app, ["doctor", "-p", str(tmp_path / "f")])
    assert r.exit_code == 1 and "Custom nodes" in r.output


def test_doctor_bad_project(tmp_path):
    r = runner.invoke(app, ["doctor", "-p", str(tmp_path)])
    assert r.exit_code == 2


def test_doctor_reads_the_current_folder_and_creates_nothing(tmp_path, monkeypatch):
    from filmkit import doctor
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("PATH", str(tmp_path / "nobin"))
    monkeypatch.setattr(doctor, "MACHINE_COMFY_URL", "http://127.0.0.1:9")
    monkeypatch.setattr(doctor, "MACHINE_AUDIO", doctor.AudioConfig(url="http://127.0.0.1:9"))
    seen = []
    real = doctor.machine_target
    monkeypatch.setattr("filmkit.cli_setup.machine_target", lambda root=None, **k: seen.append(root) or real(root, **k))
    (tmp_path / "home").mkdir()
    monkeypatch.chdir(tmp_path / "home")
    r = runner.invoke(app, ["doctor"])
    assert seen == [None] and not (tmp_path / "home" / "Movies").exists()
    work = tmp_path / "work"
    (work / "stories" / "lens").mkdir(parents=True)
    (work / "stories" / "lens" / "story.yaml").write_text("title: Lens\n")
    monkeypatch.chdir(work)
    r = runner.invoke(app, ["doctor"])
    assert seen[-1] == work and r.exit_code == 1
    assert "used by Lens" in " ".join(r.output.split())
