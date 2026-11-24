from pathlib import Path

import pytest
from typer.testing import CliRunner

from filmkit import doctor
from filmkit.cli import app
from filmkit.comfy.templates import BUILTIN_DIR
from filmkit.modelsets import (FILM_SET, STABLE_AUDIO_BYTES, STORY_SET, VOICE_RUNTIME_BYTES, download_bytes,
                               download_line, films_wanted, minutes_for, set_bytes)
from filmkit.settings import MachineSettings, save_settings
from filmkit.setup import wanted_files

runner = CliRunner()


def files_of(templates) -> set[str]:
    return {f"{f.folder}/{f.file}" for f in wanted_files(list(templates), [BUILTIN_DIR])}


def fetched(output: str) -> set[str]:
    return {line.split()[1] for line in output.splitlines() if line.startswith("fetched ")}


def test_the_sets():
    assert STORY_SET == ("qwen_edit_2511_lightning_2x", "ace_step_15_turbo")
    assert FILM_SET == ("qwen_edit_2509_lightning", "wan22_i2v_14b_lightning", "wan22_flf_14b_lightning")
    assert "upscale_models/RealESRGAN_x2.pth" in files_of(STORY_SET)


def test_set_bytes_counts_only_missing_files(tmp_path):
    files = wanted_files(list(STORY_SET), [BUILTIN_DIR])
    total = sum(f.bytes for f in files)
    assert set_bytes(STORY_SET, [BUILTIN_DIR], tmp_path) == total
    assert set_bytes(STORY_SET, [BUILTIN_DIR], None) == total               # no folder: everything counts
    first = files[0]
    (tmp_path / first.folder).mkdir()
    (tmp_path / first.folder / first.file).write_bytes(b"x")
    assert set_bytes(STORY_SET, [BUILTIN_DIR], tmp_path) == total - first.bytes


def test_minutes_at_25_mb_per_second():
    assert minutes_for(0) == 0
    assert minutes_for(1) == 1
    assert minutes_for(25_000_000 * 60) == 1
    assert minutes_for(25_000_000 * 60 + 1) == 2


def test_films_wanted(tmp_path):
    root, models = tmp_path / "root", tmp_path / "models"
    (root / "films").mkdir(parents=True)
    models.mkdir()
    assert films_wanted(None, None) is False
    assert films_wanted(root, models) is False
    shared = files_of(STORY_SET) & files_of(FILM_SET)
    assert shared                                         # the two Qwen sets share their encoder and VAE
    for rel in shared:                                    # a shared file says nothing about films
        (models / rel).parent.mkdir(parents=True, exist_ok=True)
        (models / rel).write_bytes(b"x")
    assert films_wanted(root, models) is False
    only_film = sorted(files_of(FILM_SET) - files_of(STORY_SET))[0]
    (models / only_film).parent.mkdir(parents=True, exist_ok=True)
    (models / only_film).write_bytes(b"x")
    assert films_wanted(None, models) is True
    (models / only_film).unlink()
    (root / "films" / "f").mkdir()
    (root / "films" / "f" / "film.yaml").write_text("title: F\n")
    assert films_wanted(root, None) is True


def test_setup_models_defaults_to_story_set(tmp_path, monkeypatch):
    monkeypatch.setenv("FILMKIT_FAKE_SETUP", "1")
    save_settings(MachineSettings(models_dir=str(tmp_path)))
    r = runner.invoke(app, ["setup", "models"])
    assert r.exit_code == 0, r.output
    assert fetched(r.output) == files_of(STORY_SET)


def test_setup_models_films_adds_film_set(tmp_path, monkeypatch):
    monkeypatch.setenv("FILMKIT_FAKE_SETUP", "1")
    save_settings(MachineSettings(models_dir=str(tmp_path)))
    r = runner.invoke(app, ["setup", "models", "--films"])
    assert r.exit_code == 0, r.output
    assert fetched(r.output) == files_of(STORY_SET) | files_of(FILM_SET)


def test_setup_stories_runs_models_voice_then_stable_audio(tmp_path, monkeypatch):
    monkeypatch.setenv("FILMKIT_FAKE_SETUP", "1")
    monkeypatch.setattr(doctor.MACHINE_AUDIO, "runtime", str(tmp_path / "voice"))
    monkeypatch.setattr(doctor, "MACHINE_SOUND_RUNTIME", str(tmp_path / "sa"))
    save_settings(MachineSettings(models_dir=str(tmp_path / "models")))
    r = runner.invoke(app, ["setup", "stories", "--yes"])
    assert r.exit_code == 0, r.output
    steps = [line for line in r.output.splitlines() if line.startswith("Step ")]
    assert steps == ["Step 1 of 3: the story models", "Step 2 of 3: the voice runtime", "Step 3 of 3: Stable Audio"]
    assert fetched(r.output) == files_of(STORY_SET)
    assert (tmp_path / "voice" / ".venv" / "bin" / "python").is_file()
    assert (tmp_path / "sa" / ".venv" / "bin" / "stable-audio").is_file()
    assert r.output.strip().splitlines()[-1] == "Ready for stories."


def test_setup_stories_stops_at_the_first_failure(tmp_path, monkeypatch):
    monkeypatch.setenv("FILMKIT_FAKE_SETUP", "1")
    # should a step run after all, its fake install lands here, never in the real runtimes under the home folder
    monkeypatch.setattr(doctor.MACHINE_AUDIO, "runtime", str(tmp_path / "voice"))
    monkeypatch.setattr(doctor, "MACHINE_SOUND_RUNTIME", str(tmp_path / "sa"))
    r = runner.invoke(app, ["setup", "stories", "--yes"])           # no models folder saved
    assert r.exit_code == 1
    assert "Step 2" not in r.output
    assert r.output.strip().splitlines()[-1].startswith("set the models folder first")


def installed(tmp_path):
    """Fake installed voice and Stable Audio runtimes under tmp_path; returns (voice dir, sound dir)."""
    v, sa = tmp_path / "voice", tmp_path / "sa"
    for exe in (v / ".venv" / "bin" / "python", sa / ".venv" / "bin" / "stable-audio"):
        exe.parent.mkdir(parents=True)
        exe.write_text("#!/bin/sh\n")
    return v, sa


def test_download_bytes_counts_the_runtimes_until_installed(tmp_path):
    models = tmp_path / "models"
    models.mkdir()
    story = set_bytes(STORY_SET, [BUILTIN_DIR], models)
    assert download_bytes(models, tmp_path / "nov", tmp_path / "nosa") == story + VOICE_RUNTIME_BYTES + STABLE_AUDIO_BYTES
    assert download_bytes(models, tmp_path / "nov", None) == story + VOICE_RUNTIME_BYTES        # sound off
    v, sa = installed(tmp_path)
    assert download_bytes(models, v, sa) == story
    assert download_bytes(models, v, sa, films=True) == set_bytes((*STORY_SET, *FILM_SET), [BUILTIN_DIR], models)


def test_download_line():
    assert download_line(25_000_000 * 60) == "This downloads about 1.5 GB — about 1 minute on a fast connection."
    assert download_line(30 * 10 ** 9).endswith("about 20 minutes on a fast connection.")


def stories_env(tmp_path, monkeypatch):
    monkeypatch.setenv("FILMKIT_FAKE_SETUP", "1")
    monkeypatch.setattr(doctor.MACHINE_AUDIO, "runtime", str(tmp_path / "voice"))
    monkeypatch.setattr(doctor, "MACHINE_SOUND_RUNTIME", str(tmp_path / "sa"))
    save_settings(MachineSettings(models_dir=str(tmp_path / "models")))
    return download_bytes(tmp_path / "models", tmp_path / "voice", tmp_path / "sa")


def test_setup_stories_asks_first_with_size_and_time(tmp_path, monkeypatch):
    n = stories_env(tmp_path, monkeypatch)
    r = runner.invoke(app, ["setup", "stories"], input="n\n")
    assert r.exit_code == 1
    flat = " ".join(r.output.split())
    assert download_line(n) in flat
    assert "Step 1" not in r.output and not (tmp_path / "models").exists()
    r = runner.invoke(app, ["setup", "stories"], input="y\n")
    assert r.exit_code == 0, r.output
    assert r.output.strip().splitlines()[-1] == "Ready for stories."


def test_setup_models_states_size_and_time_first(tmp_path, monkeypatch):
    monkeypatch.setenv("FILMKIT_FAKE_SETUP", "1")
    save_settings(MachineSettings(models_dir=str(tmp_path)))
    n = set_bytes(STORY_SET, [BUILTIN_DIR], tmp_path)
    r = runner.invoke(app, ["setup", "models"])
    assert r.exit_code == 0, r.output
    lines = r.output.splitlines()
    assert " ".join(lines[0].split()) == download_line(n) or download_line(n) in " ".join(r.output.split())
    assert r.output.index("This downloads") < r.output.index("fetching ")
    r = runner.invoke(app, ["setup", "models"])                           # nothing left: no size line
    assert "This downloads" not in r.output
