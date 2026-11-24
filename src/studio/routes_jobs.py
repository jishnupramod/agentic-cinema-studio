"""POST/GET /api/jobs, GET /api/jobs/{id}/log, DELETE /api/jobs/{id}: queue, list, read and cancel jobs."""
from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, ConfigDict

from .actions import Refused
from .jobs import KEEP, Job, build_job
from .projects import NotFound
from .views.stages import CHAIN_GUARDED_JOBS

router = APIRouter()


class ProjectIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: str
    name: str


class JobIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project: ProjectIn
    job: str
    target: dict = {}
    options: dict = {}


@router.post("/api/jobs", status_code=201)
def submit(body: JobIn, request: Request) -> Job:
    app = request.app
    chains = getattr(app.state, "chains", None)
    if body.job in CHAIN_GUARDED_JOBS and chains is not None \
            and chains.is_running(body.project.kind, body.project.name):
        raise Refused("stop the chain first")
    job = build_job(app.state.root, body.job, body.project.kind, body.project.name, body.target,
                    body.options)
    return app.state.runner.submit(job)


def _runners(app):
    return [app.state.runner] + ([app.state.setup_runner] if getattr(app.state, "setup_runner", None) else [])


def _owner(app, job_id: str):
    for r in _runners(app):
        try:
            r.get(job_id)
            return r
        except NotFound:
            continue
    raise NotFound(f"no job '{job_id}'")


@router.get("/api/jobs")
def list_jobs(request: Request) -> list[Job]:
    jobs = [j for r in _runners(request.app) for j in r.jobs()]
    return sorted(jobs, key=lambda j: j.created, reverse=True)[:KEEP]


@router.get("/api/jobs/{job_id}/log")
def job_log(job_id: str, request: Request):
    return PlainTextResponse(_owner(request.app, job_id).log(job_id))


@router.delete("/api/jobs/{job_id}")
def cancel(job_id: str, request: Request) -> Job:
    return _owner(request.app, job_id).cancel(job_id)
