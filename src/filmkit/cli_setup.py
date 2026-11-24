"""`acs setup stories | models | voice | stable-audio | huggingface | ffmpeg | …` and `acs doctor`: parsing and printing only -- the behaviour
lives in `filmkit.setup` and `filmkit.doctor`."""
from __future__ import annotations

from pathlib import Path
from typing import Annotated, Optional

import typer
from rich.markup import escape

from . import hf
from .cli_common import _fail, _load, console
from .comfy.templates import BUILTIN_DIR
from .doctor import film_target, machine_target, print_results, run_checks
from .modelsets import FILM_SET, STORY_SET, download_bytes, download_line, set_bytes
from .settings import MachineSettings, ensure_projects_folder, existing_root, load_settings, save_settings
from .setup import SetupError, download_models, install_ffmpeg, install_stable_audio, install_voice_runtime

setup_app = typer.Typer(no_args_is_help=True, add_completion=False,
                        help="Install what the doctor finds missing: model files, the voice runtime, Stable Audio "
                             "(and its Hugging Face sign-in), ffmpeg.")


def register(app: typer.Typer) -> None:
    app.add_typer(setup_app, name="setup")
    app.command(name="doctor")(doctor)


def _say(line: str) -> None:
    console.print(escape(line), highlight=False)


def _setup_failed(e: SetupError):
    console.print(escape(str(e)), style="red", highlight=False, soft_wrap=True)
    raise typer.Exit(1)


def _stable_audio_dir(dir_: Path | None) -> Path:
    from .doctor import MACHINE_SOUND_RUNTIME
    return Path(dir_ or MACHINE_SOUND_RUNTIME).expanduser()


def _voice_dir(dir_: Path | None) -> Path:
    from .doctor import MACHINE_AUDIO
    return Path(dir_ or MACHINE_AUDIO.runtime).expanduser()


def _models_dir(dir_: Path | None) -> Path:
    if dir_ is not None:
        return Path(dir_).expanduser()
    saved = load_settings()[0].models_dir
    if not saved:
        raise SetupError("set the models folder first (acs setup models-folder PATH, or the Setup page)")
    return Path(saved).expanduser()


@setup_app.command("stories")
def stories(yes: Annotated[bool, typer.Option("--yes", "-y", help="Don't ask before downloading")] = False) -> None:
    """Get this Mac ready for stories: the story models, then the voice runtime, then Stable Audio."""
    try:
        n = download_bytes(_models_dir(None), _voice_dir(None), _stable_audio_dir(None))
    except SetupError as e:
        _setup_failed(e)
    if n:
        _say(download_line(n))
        if not yes and not typer.confirm("Go ahead?", default=True):
            _say("Nothing was downloaded.")
            raise typer.Exit(1)
    steps = [("the story models", lambda: download_models(list(STORY_SET), _models_dir(None), [BUILTIN_DIR], log=_say)),
             ("the voice runtime", lambda: install_voice_runtime(_voice_dir(None), log=_say)),
             ("Stable Audio", lambda: install_stable_audio(_stable_audio_dir(None), log=_say))]
    for i, (what, step) in enumerate(steps, 1):
        _say(f"Step {i} of {len(steps)}: {what}")
        try:
            step()
        except SetupError as e:
            _setup_failed(e)
    _say("Ready for stories.")
    reason = hf.sound_ready(str(_stable_audio_dir(None)))
    if reason:
        _say("Sound is skipped until Stable Audio can download its model: run acs setup huggingface.")


@setup_app.command("stable-audio")
def stable_audio(dir_: Annotated[Optional[Path], typer.Option("--dir", help="Where to install")] = None) -> None:
    """Install the Stable Audio 3 runtime (git clone + uv sync)."""
    try:
        install_stable_audio(_stable_audio_dir(dir_), log=_say)
    except SetupError as e:
        _setup_failed(e)


_HF_LINES = {
    "ok": "Signed in to Hugging Face. Stable Audio can download its model; new runs make sound.",
    "no_token": "No token given. Make a read token at " + hf.TOKENS_URL + ", then run acs setup huggingface.",
    "bad_token": "Hugging Face didn't accept that token. Make a read token at " + hf.TOKENS_URL + " and run "
                 "acs setup huggingface again.",
    "licence": "Signed in, but the Stable Audio licence isn't accepted yet. Accept it at " + hf.LICENCE_URL +
               " (signed in as the same account), then run acs setup huggingface --check.",
}


@setup_app.command("huggingface")
def huggingface(check: Annotated[bool, typer.Option("--check", help="Check the saved token again; don't ask for one")]
                = False) -> None:
    """Sign in to Hugging Face so Stable Audio can download its model (accept the licence first)."""
    try:
        if check:
            status = hf.check_access()
        else:
            _say(f"1. Accept the Stable Audio licence, signed in on huggingface.co: {hf.LICENCE_URL}")
            _say(f"2. Make a read token: {hf.TOKENS_URL}")
            status = hf.sign_in(typer.prompt("3. Paste the token (it isn't shown)", hide_input=True,
                                             default="", show_default=False))
    except hf.HFUnreachable as e:
        _setup_failed(SetupError(str(e)))
    _say(_HF_LINES[status])
    if status != "ok":
        raise typer.Exit(1)


@setup_app.command("voice")
def voice(dir_: Annotated[Optional[Path], typer.Option("--dir", help="Where to install")] = None) -> None:
    """Install the local Qwen3-TTS voice runtime (uv venv + mlx-audio, then about 10 GB of models)."""
    try:
        install_voice_runtime(_voice_dir(dir_), log=_say)
    except SetupError as e:
        _setup_failed(e)


@setup_app.command("models")
def models(
    template: Annotated[Optional[list[str]], typer.Option("--template", help="Template name (repeatable)")] = None,
    films: Annotated[bool, typer.Option("--films", help="Also the film models")] = False,
    dir_: Annotated[Optional[Path], typer.Option("--dir", help="ComfyUI's models folder")] = None,
    project: Annotated[Optional[Path], typer.Option("--project", "-p", help="Also search PROJECT/workflows")] = None,
) -> None:
    """Download the missing model files: the story models, or the templates named (--films adds the film models)."""
    names = list(template or STORY_SET)
    if films:
        names += [t for t in FILM_SET if t not in names]
    dirs = ([project / "workflows"] if project else []) + [BUILTIN_DIR]
    try:
        target = _models_dir(dir_)
        n = set_bytes(names, dirs, target)
        if n:
            _say(download_line(n))
        download_models(names, target, dirs, log=_say)
    except SetupError as e:
        _setup_failed(e)


@setup_app.command("projects-folder")
def projects_folder(
    path: Annotated[Path, typer.Argument(help="Where your stories and films live")],
    if_unset: Annotated[bool, typer.Option("--if-unset", help="Keep the folder already chosen, if there is one")] = False,
) -> None:
    """Choose the folder that holds your stories and films (created if missing)."""
    path = path.expanduser().resolve()
    s = load_settings()[0]
    if if_unset and s.projects_dir:
        ensure_projects_folder(s)
        _say(f"projects folder: {Path(s.projects_dir).expanduser()}")
        return
    s = MachineSettings(**{**s.model_dump(), "projects_dir": str(path)})
    ensure_projects_folder(s)
    save_settings(s)
    _say(f"projects folder: {path}")


@setup_app.command("models-folder")
def models_folder(path: Annotated[Path, typer.Argument(help="ComfyUI's own models folder")]) -> None:
    """Tell ACS where ComfyUI's own models folder is (it must exist)."""
    path = path.expanduser().resolve()
    if not path.is_dir():
        _setup_failed(SetupError(f"{path} is not a folder; give ComfyUI's own models folder"))
    s = load_settings()[0]
    save_settings(MachineSettings(**{**s.model_dump(), "models_dir": str(path)}))
    _say(f"models folder: {path}")


@setup_app.command("gguf-nodes")
def gguf_nodes(comfy: Annotated[Optional[Path], typer.Option("--comfy", help="Comfy Desktop's folder")] = None) -> None:
    """Install the ComfyUI-GGUF nodes into Comfy Desktop (it must be running, or give --comfy)."""
    from .comfy_install import find_comfy_base, install_gguf
    from .doctor import MACHINE_COMFY_URL, _system_stats
    base = Path(comfy).expanduser() if comfy else find_comfy_base(_system_stats(MACHINE_COMFY_URL, None), Path.home())
    if base is None:
        _setup_failed(SetupError("can't find Comfy Desktop's folder: open Comfy Desktop, or give it with --comfy"))
    try:
        install_gguf(base, log=_say)
    except SetupError as e:
        _setup_failed(e)


@setup_app.command("ffmpeg")
def ffmpeg() -> None:
    """Install ffmpeg with Homebrew."""
    try:
        install_ffmpeg(log=_say)
    except SetupError as e:
        _setup_failed(e)


def doctor(project: Annotated[Optional[Path], typer.Option("--project", "-p", help="Film project folder")] = None) -> None:
    """Check that everything the pipeline needs is installed."""
    if project is None:
        target = machine_target(existing_root(Path.cwd(), load_settings()[0]))
    else:
        target = film_target(_load(project))
    raise typer.Exit(print_results(run_checks(target), console))
