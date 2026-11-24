"""GET /api/doctor and /api/{films|stories}/{name}/doctor, PUT /api/settings, GET/POST /api/setup/huggingface,
POST /api/setup/{action}."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, Body, HTTPException, Request
from fastapi.responses import JSONResponse

from filmkit import hf
from filmkit.doctor import film_target, machine_target, run_checks
from filmkit.editcore import EditInvalid
from filmkit.settings import MachineSettings, load_settings, projects_dir, save_settings
from storykit.doctor import story_target

from .projects import find, load_film_readonly, load_story
from filmkit.modelsets import download_line, minutes_for

from .setup_jobs import ACTIONS, build_setup_job, build_stories_jobs, film_models_bytes, stories_size

router = APIRouter()


def _checks(request: Request, key: str, target_fn, fresh: str | None) -> list[dict]:
    return request.app.state.doctor_cache.get(
        key, lambda: [c.to_dict() for c in run_checks(target_fn())], fresh=fresh == "1")


@router.get("/api/doctor")
def machine(request: Request, fresh: str | None = None):
    root = request.app.state.root
    settings = load_settings()[0]
    return {"checks": _checks(request, "machine", lambda: machine_target(root), fresh),
            "models_dir": settings.models_dir, "projects_dir": str(projects_dir(settings))}


@router.get("/api/films/{name}/doctor")
def film(name: str, request: Request, fresh: str | None = None):
    ref = find(request.app.state.root, "film", name)
    checks = _checks(request, f"film:{name}", lambda: film_target(load_film_readonly(ref)), fresh)
    size = film_models_bytes()
    return {"checks": checks, "film_models": {"bytes": size, "minutes": minutes_for(size)} if size else None}


@router.get("/api/stories/{name}/doctor")
def story(name: str, request: Request, fresh: str | None = None):
    ref = find(request.app.state.root, "story", name)
    return {"checks": _checks(request, f"story:{name}", lambda: story_target(load_story(ref)), fresh)}


def _full_path(raw: str) -> Path | None:
    """The folder path typed on the Setup page, home-expanded; None when it isn't a full path (relative, or with a
    NUL byte that the file system would refuse)."""
    if "\x00" in raw:
        return None
    path = Path(raw.strip()).expanduser()
    return path.resolve() if path.is_absolute() else None


def _models_dir(raw: Any) -> tuple[str | None, str | None]:
    if not isinstance(raw, str) or not raw.strip():
        return None, "give the path of ComfyUI's models folder"
    path = _full_path(raw)
    if path is None:
        return None, "give the models folder's full path (starting with / or ~)"
    if not path.is_dir():
        return None, f"{path} is not an existing folder"
    return str(path), None


def _projects_dir(raw: Any) -> tuple[str | None, str | None]:
    if not isinstance(raw, str) or not raw.strip():
        return None, "give the path of the folder for your stories and films"
    path = _full_path(raw)
    if path is None:
        return None, "give the projects folder's full path (starting with / or ~)"
    if path.exists() and not path.is_dir():
        return None, f"{path} is not a folder"
    if not path.exists() and not path.parent.is_dir():
        return None, f"{path.parent} doesn't exist"
    return str(path), None


@router.put("/api/settings")
def put_settings(request: Request, body: Any = Body(None)):
    """Save the models folder and/or the projects folder (merged into the saved settings). The projects folder is
    used from the next start of the studio; it is created then if it doesn't exist yet."""
    body = body if isinstance(body, dict) else {}
    given = [k for k in ("projects_dir", "models_dir") if k in body] or ["models_dir"]
    checks = {"models_dir": _models_dir, "projects_dir": _projects_dir}
    values, fields = {}, {}
    for key in given:
        value, problem = checks[key](body.get(key))
        if problem:
            fields[key] = problem
        else:
            values[key] = value
    if fields:
        raise EditInvalid(fields)
    saved = load_settings()[0]
    save_settings(MachineSettings(**{**saved.model_dump(), **values}))
    request.app.state.doctor_cache.clear()
    return values


@router.post("/api/setup/stories", status_code=201)
def setup_stories(request: Request, body: Any = Body(None)):
    """Queue models → voice runtime → Stable Audio. Without `confirm: true` answers 409 with the size and time."""
    n, minutes = stories_size()
    if not (isinstance(body, dict) and body.get("confirm") is True):
        return JSONResponse({"error": download_line(n), "needs_confirm": True, "bytes": n, "minutes": minutes},
                            status_code=409)
    runner = request.app.state.setup_runner
    jobs = [runner.submit(j).model_dump() for j in build_stories_jobs(request.app.state.root)]
    return JSONResponse({"jobs": jobs, "bytes": n, "minutes": minutes}, status_code=201)


def _hf_answer(status: str) -> dict:
    return {"status": status, "licence_url": hf.LICENCE_URL, "tokens_url": hf.TOKENS_URL}


@router.get("/api/setup/huggingface")
def huggingface_status(request: Request, check: str | None = None):
    """The Hugging Face sign-in for Stable Audio: from what this Mac has saved, or asked of huggingface.co with
    `?check=1`."""
    if check != "1":
        return _hf_answer(hf.local_status())
    try:
        status = hf.check_access()
    except hf.HFUnreachable as e:
        return JSONResponse({"error": str(e)}, status_code=503)
    request.app.state.doctor_cache.clear()      # the check may have recorded or forgotten access
    return _hf_answer(status)


@router.post("/api/setup/huggingface")
def huggingface_sign_in(request: Request, body: Any = Body(None)):
    """Sign in with a pasted token (sent only to huggingface.co by huggingface_hub, never echoed or stored here),
    then check the Stable Audio licence."""
    token = body.get("token") if isinstance(body, dict) else None
    if not isinstance(token, str):
        token = ""
    try:
        status = hf.sign_in(token)
    except hf.HFUnreachable as e:
        return JSONResponse({"error": str(e)}, status_code=503)
    if status in ("ok", "licence"):           # a new token was saved: the Stable Audio row changes
        request.app.state.doctor_cache.clear()
    return {"status": status}


@router.post("/api/setup/{action}", status_code=201)
def setup(action: str, request: Request, body: Any = Body(None)):
    if action not in ACTIONS:
        raise HTTPException(404, f"no setup action '{action}'")
    job = build_setup_job(request.app.state.root, action, body if body is not None else {})
    return JSONResponse(request.app.state.setup_runner.submit(job).model_dump(), status_code=201)
