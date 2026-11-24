"""The studio's FastAPI app: API routers, media, events and the built single-page app."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from filmkit.editcore import EditBroken, EditConflict, EditInvalid
from filmkit.project import ProjectError
from storykit.project import StoryError

from . import (actions, events, media, routes_actions, routes_cast, routes_chains, routes_edit, routes_film, routes_jobs,
               routes_projects, routes_publish, routes_reveal, routes_setup, routes_sound, routes_stages, routes_story)
from .chains import ChainManager
from .create import ScriptCheckFailed
from .doctor_cache import DoctorCache
from .events import EventHub
from .jobs import BadJob, JobRunner
from .projects import NotFound
from .security import make_guard
from .watch import ProjectWatcher

STATIC_DIR = Path(__file__).parent / "static"


def _publish_job_changes(runner, hub: EventHub) -> None:
    """Make the runner announce every job change (and a finished job's project) on the hub, keeping any callback
    the runner already had."""
    previous = getattr(runner, "on_change", None)

    def on_change(job) -> None:
        hub.publish("job_updated", job.model_dump())
        if job.state in ("done", "failed", "cancelled"):
            if job.project is not None:
                hub.publish("project_changed", dict(job.project))
        if previous is not None:
            previous(job)

    runner.on_change = on_change


def _clear_doctor_on_setup_end(runner, cache: DoctorCache) -> None:
    """Forget the doctor's cached results when a setup job ends. Install it after `_publish_job_changes`: the cache
    is cleared before `job_updated` is published, so a page that re-fetches the doctor on that event sees fresh
    results."""
    previous = getattr(runner, "on_change", None)

    def on_change(job) -> None:
        if job.state in ("done", "failed", "cancelled"):
            cache.clear()
        if previous is not None:
            previous(job)

    runner.on_change = on_change


def _drive_chains(runner, chains: ChainManager) -> None:
    """Hand every job change to the chains (after the callbacks the runner already has)."""
    previous = getattr(runner, "on_change", None)

    def on_change(job) -> None:
        if previous is not None:
            previous(job)
        chains.on_job_change(job)

    runner.on_change = on_change


def create_app(root: Path, key: str, *, port: int = 8787, runner=None, setup_runner=None,
               static_dir: Path | None = None) -> FastAPI:
    root = Path(root).resolve()
    runner = runner if runner is not None else JobRunner(root)
    setup_runner = setup_runner if setup_runner is not None else JobRunner(root, jobs_dir=".studio/setup-jobs")
    doctor_cache = DoctorCache()

    hub = EventHub()
    watcher = ProjectWatcher(root, hub)
    _publish_job_changes(runner, hub)
    _publish_job_changes(setup_runner, hub)
    _clear_doctor_on_setup_end(setup_runner, doctor_cache)    # after the publisher: clear, then publish
    chains = ChainManager(root, runner, hub.publish)
    _drive_chains(runner, chains)

    @asynccontextmanager
    async def lifespan(app):
        hub.bind(asyncio.get_running_loop())
        try:
            watcher.start()
            chains.mark_stale()                    # before the runner starts: its queued chain job is cancelled
            getattr(runner, "start", lambda: None)()
            getattr(setup_runner, "start", lambda: None)()
            yield
        finally:
            try:
                chains.close()                     # before the runner stops, so no chain reacts to the stop
            except Exception:
                pass
            await asyncio.to_thread(getattr(runner, "stop", lambda: None))
            await asyncio.to_thread(getattr(setup_runner, "stop", lambda: None))
            await watcher.stop()
            hub.close()
            await asyncio.sleep(0)

    app = FastAPI(title="Studio", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.root, app.state.key, app.state.port, app.state.runner = root, key, port, runner
    app.state.hub, app.state.chains = hub, chains
    app.state.watcher = watcher
    app.state.setup_runner, app.state.doctor_cache = setup_runner, doctor_cache
    app.middleware("http")(make_guard(key, port))

    @app.get("/api/health")
    def health():
        return {"ok": True}

    @app.exception_handler(NotFound)
    def not_found(request, exc):
        return JSONResponse({"error": str(exc) or "not found"}, status_code=404)

    @app.exception_handler(BadJob)
    def bad_job(request, exc):
        return JSONResponse({"error": str(exc)}, status_code=400)

    @app.exception_handler(actions.Refused)
    def refused(request, exc):
        return JSONResponse({"error": str(exc), "can_force": exc.can_force}, status_code=409)

    @app.exception_handler(EditConflict)
    def edit_conflict(request, exc):
        return JSONResponse({"error": str(exc), "conflict": exc.current}, status_code=409)

    @app.exception_handler(EditBroken)
    def edit_broken(request, exc):
        return JSONResponse({"error": str(exc)}, status_code=409)

    @app.exception_handler(ScriptCheckFailed)
    def script_check_failed(request, exc):
        return JSONResponse(exc.to_json(), status_code=422)

    @app.exception_handler(EditInvalid)
    def edit_invalid(request, exc):
        return JSONResponse({"error": str(exc), "fields": exc.fields}, status_code=422)

    @app.exception_handler(ProjectError)
    @app.exception_handler(StoryError)
    def broken_project(request, exc):
        return JSONResponse({"error": str(exc), "can_force": False}, status_code=409)

    app.include_router(routes_projects.router)
    app.include_router(media.router)
    app.include_router(routes_film.router)
    app.include_router(routes_story.router)
    app.include_router(routes_stages.router)
    app.include_router(routes_chains.router)
    app.include_router(routes_cast.router)
    app.include_router(routes_sound.router)
    app.include_router(routes_publish.router)
    app.include_router(routes_reveal.router)
    app.include_router(routes_actions.router)
    app.include_router(routes_edit.router)
    app.include_router(routes_setup.router)
    app.include_router(routes_jobs.router)
    app.include_router(events.router)

    static = Path(static_dir) if static_dir else STATIC_DIR

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        if path.startswith(("api/", "media/")):
            raise HTTPException(404)
        target = (static / path).resolve()
        if path and target.is_file() and static.resolve() in target.parents:
            return FileResponse(target)
        index = static / "index.html"
        if not index.is_file():
            raise HTTPException(404, "frontend not built")
        return FileResponse(index)

    return app
