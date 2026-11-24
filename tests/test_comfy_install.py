import json
from pathlib import Path

import httpx
import pytest

from filmkit import comfy_install
from filmkit.comfy_install import find_comfy_base, find_models_dir, install_gguf
from filmkit.settings import MachineSettings
from filmkit.doctor import run_checks
from tests.test_doctor import GOOD_ENGINES, object_info, target, transport as doctor_transport, by_id, tools  # noqa: F401


def stats(*argv):
    return {"system": {"argv": list(argv)}}


def test_find_base_from_base_directory_arg(tmp_path):
    s = stats("/x/main.py", "--base-directory", "/Users/a/ComfyUI-Installs/n/ComfyUI", "--port", "8000")
    assert find_comfy_base(s, tmp_path) == Path("/Users/a/ComfyUI-Installs/n/ComfyUI")


def test_find_base_from_main_py(tmp_path):
    assert find_comfy_base(stats("/opt/Comfy/ComfyUI/main.py", "--port", "8188"), tmp_path) == Path("/opt/Comfy/ComfyUI")


def test_find_base_fallback_locations(tmp_path):
    (tmp_path / "ComfyUI" / "custom_nodes").mkdir(parents=True)
    assert find_comfy_base(None, tmp_path) == tmp_path / "ComfyUI"
    (tmp_path / "Documents" / "ComfyUI" / "custom_nodes").mkdir(parents=True)
    assert find_comfy_base({}, tmp_path) == tmp_path / "Documents" / "ComfyUI"


def test_find_base_none(tmp_path):
    assert find_comfy_base(None, tmp_path) is None
    assert find_comfy_base({"system": {"argv": "junk"}}, tmp_path) is None


def ready(base):
    (base / "custom_nodes").mkdir(parents=True, exist_ok=True)
    (base / ".venv" / "bin").mkdir(parents=True, exist_ok=True)
    (base / ".venv" / "bin" / "python3").write_text("")


def test_install_gguf_commands(tmp_path, monkeypatch):
    monkeypatch.setenv("ACS_FAKE_SETUP", "0")
    ready(tmp_path)
    calls, lines = [], []
    install_gguf(tmp_path, run=lambda argv, cwd=None: calls.append(argv) or 0, log=lines.append)
    pack = tmp_path / "custom_nodes" / "ComfyUI-GGUF"
    assert calls[0] == ["git", "clone", "https://github.com/city96/ComfyUI-GGUF", str(pack)]
    assert calls[1] == ["uv", "pip", "install", "--python", str(tmp_path / ".venv/bin/python3"),
                        "-r", str(pack / "requirements.txt")]
    assert lines[-1] == "Restart Comfy Desktop to load the new nodes."


def test_install_gguf_skips_existing_clone(tmp_path, monkeypatch):
    monkeypatch.setenv("ACS_FAKE_SETUP", "0")
    ready(tmp_path)
    (tmp_path / "custom_nodes" / "ComfyUI-GGUF").mkdir(parents=True)
    calls = []
    install_gguf(tmp_path, run=lambda argv, cwd=None: calls.append(argv) or 0, log=lambda s: None)
    assert len(calls) == 1 and calls[0][:3] == ["uv", "pip", "install"]


def test_install_gguf_fake(tmp_path, monkeypatch):
    monkeypatch.setenv("ACS_FAKE_SETUP", "1")
    lines = []
    install_gguf(tmp_path, run=lambda *a, **k: pytest.fail("ran"), log=lines.append)
    assert lines[-1] == "Restart Comfy Desktop to load the new nodes."


def _rows(tmp_path, tools, with_base):
    info = object_info(["qwen_edit_2509_lightning"], drop_node="UnetLoaderGGUF")
    info.pop("UnetLoaderGGUF", None)

    def handler(req):
        if req.url.path == "/system_stats" and with_base:
            return httpx.Response(200, json=stats("main.py", "--base-directory", str(tmp_path / "base")))
        if req.url.path == "/system_stats":
            return httpx.Response(404)
        return doctor_transport(info, GOOD_ENGINES).handle_request(req)
    return by_id(run_checks(target(), settings=(MachineSettings(), None), transport=httpx.MockTransport(handler),
                            home=tmp_path / "home"))["comfy-nodes"]


def test_doctor_offers_action_only_with_base(tmp_path, tools):
    row = _rows(tmp_path, tools, True)
    assert row.action == "gguf-nodes" and row.action_args == {"dir": str(tmp_path / "base")}
    assert "ComfyUI-GGUF" in row.fix and "acs setup gguf-nodes --comfy" in row.fix
    assert "Then restart Comfy Desktop." in row.fix
    row = _rows(tmp_path, tools, False)
    assert row.action is None
    assert "git clone https://github.com/city96/ComfyUI-GGUF" in row.fix and "uv pip install" in row.fix


def _refused(base, monkeypatch, match):
    monkeypatch.setenv("ACS_FAKE_SETUP", "0")
    calls = []
    with pytest.raises(comfy_install.SetupError, match=match):
        install_gguf(base, run=lambda argv, cwd=None: calls.append(argv) or 0, log=lambda s: None)
    assert calls == []


def test_install_gguf_rejects_relative_dir(monkeypatch):
    _refused(Path("some/where"), monkeypatch, "full folder path")


def test_install_gguf_needs_custom_nodes(tmp_path, monkeypatch):
    (tmp_path / ".venv" / "bin").mkdir(parents=True)
    (tmp_path / ".venv" / "bin" / "python3").write_text("")
    _refused(tmp_path, monkeypatch, "isn't a ComfyUI folder")
    assert not (tmp_path / "custom_nodes").exists()


def test_install_gguf_needs_the_venv(tmp_path, monkeypatch):
    (tmp_path / "custom_nodes").mkdir()
    _refused(tmp_path, monkeypatch, "Python wasn't found")
    assert not (tmp_path / "custom_nodes" / "ComfyUI-GGUF").exists()


# --- the newer Comfy Desktop: a relative main.py, the folders in its own Application Support files ----------------

def desktop(home: Path, installs: list[dict] | str) -> Path:
    d = home / "Library" / "Application Support" / "Comfy Desktop"
    d.mkdir(parents=True, exist_ok=True)
    (d / "installations.json").write_text(installs if isinstance(installs, str) else json.dumps(installs))
    return d


def install_at(path: Path) -> Path:
    (path / "ComfyUI" / "custom_nodes").mkdir(parents=True)
    return path


def model_paths(path: Path, base_path: str, default: bool = True) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"comfy.desktop_0:\n  base_path: '{base_path}'\n  is_default: {str(default).lower()}\n"
                    "  'loras': 'loras/'\n")
    return path


def new_desktop_stats(home: Path, inst: str = "inst-2"):
    cfg = home / "Library" / "Application Support" / "Comfy Desktop" / "instance-model-paths" / f"{inst}.yaml"
    return stats("ComfyUI/main.py", "--enable-manager", "--extra-model-paths-config", str(cfg),
                 "--output-directory", str(home / "ComfyUI-Shared" / "output")), cfg


def test_find_base_relative_main_py_from_the_matching_installation(tmp_path):
    one, two = install_at(tmp_path / "Installs" / "one"), install_at(tmp_path / "Installs" / "two")
    desktop(tmp_path, [{"id": "inst-1", "installPath": str(one)}, {"id": "inst-cloud", "remoteUrl": "https://x"},
                       {"id": "inst-2", "installPath": str(two)}])
    s, _ = new_desktop_stats(tmp_path, "inst-2")
    assert find_comfy_base(s, tmp_path) == two / "ComfyUI"


def test_find_base_relative_main_py_with_one_installation(tmp_path):
    one = install_at(tmp_path / "Installs" / "one")
    desktop(tmp_path, [{"id": "inst-1", "installPath": str(one)}, {"id": "inst-cloud", "remoteUrl": "https://x"}])
    s, _ = new_desktop_stats(tmp_path, "inst-unknown")
    assert find_comfy_base(s, tmp_path) == one / "ComfyUI"


def test_find_base_ignores_a_relative_main_py_that_comfy_desktop_did_not_start(tmp_path):
    one = install_at(tmp_path / "Installs" / "one")
    desktop(tmp_path, [{"id": "inst-1", "installPath": str(one)}])
    s = stats("ComfyUI/main.py", "--extra-model-paths-config", str(tmp_path / "elsewhere" / "inst-1.yaml"))
    assert find_comfy_base(s, tmp_path) == one / "ComfyUI"     # not the running one: the not-running fallback
    import shutil
    shutil.rmtree(one)
    assert find_comfy_base(s, tmp_path) is None


def test_find_base_with_several_installs_and_no_match(tmp_path):
    one, two = install_at(tmp_path / "Installs" / "one"), install_at(tmp_path / "Installs" / "two")
    desktop(tmp_path, [{"id": "inst-1", "installPath": str(one)}, {"id": "inst-2", "installPath": str(two)}])
    s, _ = new_desktop_stats(tmp_path, "inst-9")
    assert find_comfy_base(s, tmp_path) == one / "ComfyUI"     # the first that has a ComfyUI folder


def test_find_base_skips_a_matched_install_without_comfyui(tmp_path):
    empty = tmp_path / "Installs" / "empty"
    empty.mkdir(parents=True)
    desktop(tmp_path, [{"id": "inst-2", "installPath": str(empty)}])
    s, _ = new_desktop_stats(tmp_path, "inst-2")
    assert find_comfy_base(s, tmp_path) is None


def test_find_base_never_returns_a_relative_folder(tmp_path):
    assert find_comfy_base(stats("ComfyUI/main.py", "--port", "8000"), tmp_path) is None
    desktop(tmp_path, "not json")
    assert find_comfy_base(stats("ComfyUI/main.py"), tmp_path) is None
    desktop(tmp_path, [{"id": "a", "installPath": "relative/path"}, {"id": "b", "installPath": 7}, "junk"])
    assert find_comfy_base(stats("ComfyUI/main.py"), tmp_path) is None


def test_find_base_from_installations_when_comfy_is_not_running(tmp_path):
    gone = tmp_path / "Installs" / "gone"
    one = install_at(tmp_path / "Installs" / "one")
    desktop(tmp_path, [{"id": "inst-0", "installPath": str(gone)}, {"id": "inst-1", "installPath": str(one)}])
    assert find_comfy_base(None, tmp_path) == one / "ComfyUI"


def test_find_models_dir_from_the_extra_model_paths_config(tmp_path):
    shared = tmp_path / "ComfyUI-Shared" / "models"
    shared.mkdir(parents=True)
    s, cfg = new_desktop_stats(tmp_path)
    model_paths(cfg, str(shared))
    assert find_models_dir(s, tmp_path) == shared


def test_find_models_dir_falls_back_to_shared_model_paths(tmp_path):
    shared = tmp_path / "ComfyUI-Shared" / "models"
    shared.mkdir(parents=True)
    d = desktop(tmp_path, [])
    model_paths(d / "shared_model_paths.yaml", str(shared))
    assert find_models_dir(None, tmp_path) == shared                 # Comfy isn't running
    s, cfg = new_desktop_stats(tmp_path)                               # its config is gone or unreadable
    assert find_models_dir(s, tmp_path) == shared
    cfg.parent.mkdir(parents=True)
    cfg.write_text("::: not yaml")
    assert find_models_dir(s, tmp_path) == shared


def test_find_models_dir_skips_entries_that_are_not_the_default_or_do_not_exist(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    s, cfg = new_desktop_stats(tmp_path)
    model_paths(cfg, str(real), default=False)
    assert find_models_dir(s, tmp_path) is None
    model_paths(cfg, str(tmp_path / "missing"))
    assert find_models_dir(s, tmp_path) is None


def test_find_models_dir_reads_a_relative_base_path_next_to_its_file(tmp_path):
    s, cfg = new_desktop_stats(tmp_path)
    model_paths(cfg, "models")
    (cfg.parent / "models").mkdir()
    assert find_models_dir(s, tmp_path) == cfg.parent / "models"


def test_find_models_dir_odd_files(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    s, cfg = new_desktop_stats(tmp_path)
    cfg.parent.mkdir(parents=True)
    cfg.write_text("- base_path: /x\n  is_default: true\n")              # a list, not a mapping
    assert find_models_dir(s, tmp_path) is None
    (tmp_path / "m").mkdir()
    cfg.write_text("a:\n  base_path: '~/m'\n  is_default: true\n")
    assert find_models_dir(s, tmp_path) == tmp_path / "m"


def test_find_models_dir_in_the_comfy_folder(tmp_path):
    base = tmp_path / "Documents" / "ComfyUI"
    (base / "custom_nodes").mkdir(parents=True)
    assert find_models_dir(None, tmp_path) is None
    (base / "models").mkdir()
    assert find_models_dir(None, tmp_path) == base / "models"
