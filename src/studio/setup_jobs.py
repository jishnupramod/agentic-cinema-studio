"""Setup jobs: the doctor's one-click fixes, run as `acs setup …` in the studio's setup lane (no project)."""
from __future__ import annotations

import sys
import time
import uuid
from pathlib import Path

from filmkit.comfy.templates import BUILTIN_DIR, TemplateError, load_template
from filmkit import doctor
from filmkit.editcore import EditInvalid
from filmkit.modelsets import FILM_SET, STORY_SET, download_bytes, minutes_for, set_bytes
from filmkit.settings import load_settings
from filmkit.setup import SetupError, missing_files, wanted_files

from .actions import Refused
from .jobs import BadJob, Job
from .projects import find, load_film_readonly, load_story

ACTIONS = ("stable-audio", "voice", "models", "ffmpeg", "gguf-nodes")


def _job(action: str, label: str, args: list[str]) -> Job:
    return Job(id="j" + uuid.uuid4().hex[:12], kind=f"setup.{action}", project=None, target={}, label=label,
               argv=[sys.executable, "-m", "acs", "setup", action, *args], created=time.time())


def _project_dir(root: Path, project) -> Path | None:
    if project is None:
        return None
    if not isinstance(project, dict) or set(project) != {"kind", "name"}:
        raise BadJob("project must be {kind, name}")
    return find(root, project["kind"], project["name"]).path          # NotFound -> 404


def build_setup_job(root: Path, action: str, body: dict) -> Job:
    """Raises BadJob (400, also for an unknown action: the route checks that first), NotFound (404), Refused (409)."""
    if action not in ACTIONS:
        raise BadJob(f"no setup action '{action}'")
    if not isinstance(body, dict):
        raise BadJob("body must be an object")
    pdir = _project_dir(root, body.get("project"))
    if action == "ffmpeg":
        return _job(action, "Install ffmpeg", [])
    if action == "gguf-nodes":
        folder = body.get("dir")
        if folder is not None and not isinstance(folder, str):
            raise BadJob("dir must be a folder path")
        if folder and not Path(folder).is_absolute():
            raise EditInvalid({"dir": "give Comfy Desktop's full folder path"})
        return _job(action, "Install the ComfyUI-GGUF nodes", ["--comfy", folder] if folder else [])
    if action == "stable-audio":
        runtime = doctor.MACHINE_SOUND_RUNTIME
        if pdir is not None:
            ref = find(root, body["project"]["kind"], body["project"]["name"])
            cfg = load_film_readonly(ref).film if ref.kind == "film" else load_story(ref).story
            runtime = cfg.sound.runtime
        return _job(action, "Install Stable Audio", ["--dir", str(Path(runtime).expanduser())])
    if action == "voice":
        runtime = doctor.MACHINE_AUDIO.runtime
        if pdir is not None:
            ref = find(root, body["project"]["kind"], body["project"]["name"])
            cfg = load_film_readonly(ref).film.audio if ref.kind == "film" else load_story(ref).story.voice
            runtime = cfg.runtime
        return _job(action, "Install the voice runtime", ["--dir", str(Path(runtime).expanduser())])
    models_dir = load_settings()[0].models_dir
    if not models_dir:
        raise Refused("set the models folder first")
    films = body.get("films", False)
    if not isinstance(films, bool):
        raise BadJob("films must be true or false")
    given = body.get("templates")
    templates = list(STORY_SET) if given is None else given
    if not isinstance(templates, list) or not templates or not all(isinstance(t, str) and t for t in templates):
        raise BadJob("templates must be a list of template names")
    if films:
        templates = templates + [t for t in FILM_SET if t not in templates]
    dirs = ([pdir / "workflows"] if pdir else []) + [BUILTIN_DIR]
    for t in templates:
        try:
            load_template(t, dirs)
        except TemplateError as e:
            raise BadJob(str(e)) from e
    try:
        size = sum(f.bytes for f in missing_files(wanted_files(templates, dirs), Path(models_dir)))
    except (SetupError, KeyError) as e:      # a custom manifest that is malformed (e.g. a model without `folder`)
        raise BadJob(f"can't read the template's model list: {e}") from e
    args = ([a for t in given for a in ("--template", t)] if given is not None else []) + \
        (["-p", str(pdir)] if pdir else []) + (["--films"] if films else [])
    return _job(action, f"Download models (≈ {size / 1e9:.1f} GB)", args)


def stories_size() -> tuple[int, int]:
    """(bytes, minutes) `acs setup stories` still has to download (see filmkit.modelsets.download_bytes).
    Raises Refused without a models folder."""
    models_dir = load_settings()[0].models_dir
    if not models_dir:
        raise Refused("set the models folder first")
    n = download_bytes(models_dir, doctor.MACHINE_AUDIO.runtime, doctor.MACHINE_SOUND_RUNTIME)
    return n, minutes_for(n)


def build_stories_jobs(root: Path) -> list[Job]:
    """The three setup jobs that get a Mac ready for stories, in the order they must run."""
    return [build_setup_job(root, a, {}) for a in ("models", "voice", "stable-audio")]


def film_models_bytes() -> int | None:
    """What `acs setup models --films` would download when some film model is missing; None when nothing is
    missing or there is no models folder to look in."""
    models_dir = load_settings()[0].models_dir
    if not models_dir or set_bytes(FILM_SET, [BUILTIN_DIR], models_dir) == 0:
        return None
    return set_bytes((*STORY_SET, *FILM_SET), [BUILTIN_DIR], models_dir)
