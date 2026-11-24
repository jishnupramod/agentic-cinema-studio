"""Find Comfy Desktop's folder and install the ComfyUI-GGUF nodes into it (`acs setup gguf-nodes`)."""
from __future__ import annotations

from pathlib import Path

from .setup import Log, Run, SetupError, _fake, _run

GGUF_URL = "https://github.com/city96/ComfyUI-GGUF"
RESTART_LINE = "Restart Comfy Desktop to load the new nodes."


DESKTOP_DIR = ("Library", "Application Support", "Comfy Desktop")


def _argv(system_stats: dict | None) -> list[str]:
    try:
        argv = system_stats["system"]["argv"] if system_stats else None
    except (KeyError, TypeError):
        return []
    return argv if isinstance(argv, list) and all(isinstance(a, str) for a in argv) else []


def _flag_values(argv: list[str], flag: str) -> list[str]:
    """Every value given to `flag` (it may repeat, and take several values each time)."""
    out, taking = [], False
    for a in argv:
        if a == flag:
            taking = True
        elif a.startswith("--"):
            taking = False
        elif taking:
            out.append(a)
    return out


def _desktop_installs(home: Path) -> list[tuple[str, Path]]:
    """Comfy Desktop's local installations, (id, folder), from its installations.json; cloud ones have no folder."""
    import json
    try:
        data = json.loads((Path(home).joinpath(*DESKTOP_DIR) / "installations.json").read_text())
    except (OSError, ValueError):
        return []
    out = []
    for e in data if isinstance(data, list) else []:
        if isinstance(e, dict) and isinstance(e.get("installPath"), str) and Path(e["installPath"]).is_absolute():
            out.append((str(e.get("id", "")), Path(e["installPath"])))
    return out


def find_comfy_base(system_stats: dict | None, home: Path) -> Path | None:
    """Comfy Desktop's ComfyUI folder (the one holding custom_nodes and .venv), or None. Read from ComfyUI's
    /system_stats argv when it runs; newer Comfy Desktop starts a relative ComfyUI/main.py from its install folder,
    named in installations.json under the id its --extra-model-paths-config file is named after. When ComfyUI
    isn't running: an installation that has a ComfyUI folder, else a usual place under `home`."""
    argv = _argv(system_stats)
    if base := _flag_values(argv, "--base-directory"):
        return Path(base[0])
    installs = _desktop_installs(home)
    main = next((Path(a) for a in argv if Path(a).name == "main.py"), None)
    if main is not None and main.is_absolute():
        return main.parent
    if main is not None:                       # only Comfy Desktop's own launch names its install, never a guess
        desktop = Path(home).joinpath(*DESKTOP_DIR)
        configs = [Path(c) for c in _flag_values(argv, "--extra-model-paths-config")]
        if any(desktop in c.parents for c in configs):
            ids = {c.stem for c in configs}
            match = [p for i, p in installs if i in ids] or ([installs[0][1]] if len(installs) == 1 else [])
            if match and (match[0] / main.parent / "custom_nodes").is_dir():
                return match[0] / main.parent
    for d in [p / "ComfyUI" for _, p in installs] + [Path(home) / "Documents" / "ComfyUI", Path(home) / "ComfyUI"]:
        if (d / "custom_nodes").is_dir():
            return d
    return None


def _default_models(config: Path) -> Path | None:
    """The base_path of the is_default entry in a ComfyUI extra-model-paths file (relative to the file's folder)."""
    import yaml
    try:
        data = yaml.safe_load(config.read_text())
    except (OSError, ValueError, yaml.YAMLError):
        return None
    for entry in data.values() if isinstance(data, dict) else []:
        if isinstance(entry, dict) and entry.get("is_default") is True and isinstance(entry.get("base_path"), str):
            path = Path(entry["base_path"]).expanduser()
            return path if path.is_absolute() else config.parent / path
    return None


def find_models_dir(system_stats: dict | None, home: Path) -> Path | None:
    """ComfyUI's own models folder, or None: the default entry of the --extra-model-paths-config file(s) ComfyUI
    was started with, else Comfy Desktop's shared_model_paths.yaml, else models inside the ComfyUI folder."""
    configs = [Path(c) for c in _flag_values(_argv(system_stats), "--extra-model-paths-config")]
    configs.append(Path(home).joinpath(*DESKTOP_DIR) / "shared_model_paths.yaml")
    for c in configs:
        models = _default_models(c)
        if models is not None and models.is_dir():
            return models
    base = find_comfy_base(system_stats, home)
    return base / "models" if base is not None and base.is_absolute() and (base / "models").is_dir() else None


def manual_commands(base: str = "<ComfyUI folder>") -> list[str]:
    pack = f"{base}/custom_nodes/ComfyUI-GGUF"
    return [f"git clone {GGUF_URL} {pack}",
            f"uv pip install --python {base}/.venv/bin/python3 -r {pack}/requirements.txt"]


def install_gguf(base: Path, *, run: Run = _run, log: Log = print) -> None:
    base = Path(base).expanduser()
    if not base.is_absolute():
        raise SetupError("give Comfy Desktop's full folder path (it starts with /)")
    pack = base / "custom_nodes" / "ComfyUI-GGUF"
    if _fake():
        log(f"installing ComfyUI-GGUF into {base} (fake)")
        log(RESTART_LINE)
        return
    if not (base / "custom_nodes").is_dir():
        raise SetupError(f"{base} isn't a ComfyUI folder (no custom_nodes inside). Pass --comfy with its ComfyUI folder.")
    py = base / ".venv" / "bin" / "python3"
    if not py.exists():
        raise SetupError(f"Comfy Desktop's Python wasn't found at {py}. Open Comfy Desktop once, "
                         "or pass --comfy with its ComfyUI folder.")
    if pack.exists():
        log("ComfyUI-GGUF is already downloaded")
    else:
        log(f"downloading ComfyUI-GGUF into {pack}")
        if run(["git", "clone", GGUF_URL, str(pack)]):
            raise SetupError("git clone failed: check your network and that git is installed")
    log("installing its requirements into Comfy Desktop's Python")
    if run(["uv", "pip", "install", "--python", str(py),
            "-r", str(pack / "requirements.txt")]):
        raise SetupError("installing the requirements failed: see the log above")
    log(RESTART_LINE)
