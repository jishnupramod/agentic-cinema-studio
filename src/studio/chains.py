"""The pipeline chain ("Run until it needs me"): queue the job for a project's next step, and each time that job
succeeds read the project again and queue the following one, until a step needs you, everything is done, a job
fails or is cancelled, you stop it, or it would loop: the same command comes back with its stage's detail unchanged,
or the same command would be queued a fourth time in a row (a command that only drafts a plan, like
`acs story sound`, comes back once with new detail and that is progress).

State lives in `<root>/.studio/chains.json`, one chain per project. A chain never runs an approve job and never
resumes after a restart.

Threading: `on_job_change` is the runner's `on_change` hook, so it runs on the runner's worker thread (and on any
thread that submits or cancels). The runner never holds its own lock while it calls `on_change`, so submitting
the next job from inside the hook is safe and needs no deferral. All chain state is guarded by this manager's own
re-entrant lock; the only lock order is chain lock -> runner lock (inside `runner.submit`), and the runner never
calls back into the chain while holding its lock, so the two cannot deadlock."""
from __future__ import annotations

import json
import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Literal

from pydantic import BaseModel

from .jobs import build_job
from .projects import NotFound, find, load_film_readonly, load_story
from .views.stages import APPROVE_JOBS, CHAIN_GUARDED_JOBS, COMMAND_JOBS

ChainState = Literal["running", "waiting", "finished", "failed", "stopped", "stuck"]
_FINAL_JOB_STATES = ("done", "failed", "cancelled")
STALE_REASON = "studio restarted"   # a chain the studio stopped at shutdown or found running at startup
MAX_REPEATS = 3                     # the most times one command is queued in a row within one chain


class ChainConflict(Exception):
    """A chain request the server refuses with 409 (a chain already runs for the project, or a stage job is
    queued or running for it)."""


class Chain(BaseModel):
    project: dict                 # {"kind", "name"}
    state: ChainState
    started: float
    step: str | None = None       # label of the current/last step
    job_id: str | None = None     # the job the chain is waiting on
    last_command: str | None = None
    last_why: str | None = None   # the stage detail when last_command was queued (absent in an older chains.json)
    reason: str | None = None     # why it stopped/waits
    history: list[dict] = []      # [{"command", "job_id", "state"}]
    stop_requested: bool = False


@dataclass(frozen=True)
class ChainStep:
    """What a project needs next: the library's NextStep plus its stage's label.
    `stage` is None when every stage is done or off; `command` is the library command (without -p) when the
    stage is ready to run, else None (needs you, or blocked)."""
    stage: str | None
    label: str | None
    command: str | None
    why: str
    needs_you: bool


def library_next_step(root: Path, kind: str, name: str) -> ChainStep:
    """The real lookup: load the project read-only and ask filmkit/storykit for the next step."""
    ref = find(root, kind, name)
    if kind == "film":
        from filmkit.stages import next_step, stages
        project = load_film_readonly(ref)
    else:
        from storykit.stages import next_step, stages
        project = load_story(ref)
    labels = {s.id: s.label for s in stages(project)}
    nxt = next_step(project)
    return ChainStep(stage=nxt.stage, label=labels.get(nxt.stage) if nxt.stage else None, command=nxt.command,
                     why=nxt.why, needs_you=nxt.needs_you)


class ChainManager:
    def __init__(self, root: Path, runner, publish: Callable[[str, dict], None], *,
                 next_for: Callable[[str, str], ChainStep] | None = None):
        self.root, self.runner, self.publish = Path(root), runner, publish
        self.next_for = next_for if next_for is not None else (lambda k, n: library_next_step(self.root, k, n))
        self._path = self.root / ".studio" / "chains.json"
        self._lock = threading.RLock()
        self._chains: dict[tuple[str, str], Chain] = {(c.project["kind"], c.project["name"]): c
                                                      for c in self._load()}

    # persistence
    def _load(self) -> list[Chain]:
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
            return [Chain.model_validate(d) for d in data]
        except (OSError, ValueError):
            return []

    def _persist(self) -> None:
        """Lock held. Atomic write; the folder and file appear only on the first write."""
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps([c.model_dump() for c in self._chains.values()], indent=1), encoding="utf-8")
        os.replace(tmp, self._path)

    def _changed(self, chain: Chain) -> Chain:
        """Lock held. Persist, publish, and return a copy for the caller."""
        self._persist()
        snap = chain.model_copy(deep=True)
        try:
            self.publish("chain_updated", snap.model_dump())
        except Exception:
            pass
        return snap

    # public API
    def mark_stale(self) -> None:
        """At startup, before the runner starts: a chain still marked running belongs to a studio that is gone.
        It is stopped and never resumes; a job of it still queued in the runner's history is cancelled so it does
        not run now."""
        self._stop_all()

    def close(self) -> None:
        """At shutdown, before the runner stops: stop every running chain first, so the end of its job (killed by
        the runner, or a late exit 0) is ignored and nothing new is queued, and cancel its job if still queued."""
        self._stop_all()

    def _stop_all(self) -> None:
        with self._lock:
            stale = [c for c in self._chains.values() if c.state == "running"]
            for c in stale:                       # stopped before cancelling: the cancel's report is then ignored
                c.state, c.reason = "stopped", STALE_REASON
            for c in stale:
                self._cancel_if_queued(c.job_id)
                self._changed(c)

    def _cancel_if_queued(self, job_id: str | None) -> None:
        get, cancel = getattr(self.runner, "get", None), getattr(self.runner, "cancel", None)
        if job_id is None or get is None or cancel is None:
            return
        try:
            if get(job_id).state == "queued":
                cancel(job_id)
        except Exception:
            pass                                  # an unknown (trimmed) job: nothing to cancel

    def get(self, kind: str, name: str) -> Chain | None:
        with self._lock:
            chain = self._chains.get((kind, name))
            return chain.model_copy(deep=True) if chain else None

    def is_running(self, kind: str, name: str) -> bool:
        with self._lock:
            chain = self._chains.get((kind, name))
            return chain is not None and chain.state == "running"

    def start(self, kind: str, name: str) -> Chain:
        """Errors computing the first step (an unknown project, a broken one, a bad job) propagate; no chain is
        recorded for them."""
        with self._lock:
            if self.is_running(kind, name):
                raise ChainConflict("a chain is already running")
            if self._stage_job_pending(kind, name):
                raise ChainConflict("a stage job is already queued for this project")
            chain = Chain(project={"kind": kind, "name": name}, state="running", started=time.time())
            self._advance(chain, self.next_for(kind, name), after=None)
            self._chains[(kind, name)] = chain
            return self._changed(chain)

    def _stage_job_pending(self, kind: str, name: str) -> bool:
        project = {"kind": kind, "name": name}
        return any(j.kind in CHAIN_GUARDED_JOBS and j.state in ("queued", "running") and j.project == project
                   for j in self.runner.jobs())

    def stop(self, kind: str, name: str) -> Chain:
        """Ask a running chain to stop once its current job ends (a running job is not killed). A job of it still
        queued is cancelled and the chain stops now."""
        with self._lock:
            chain = self._chains.get((kind, name))
            if chain is None:
                raise NotFound(f"no chain for {kind} '{name}'")
            if chain.state != "running":
                return chain.model_copy(deep=True)
            chain.stop_requested = True
            if self._job_state(chain.job_id) == "queued":
                chain.state, chain.reason = "stopped", "stopped by you"   # before cancelling: its report is ignored
                self._cancel_if_queued(chain.job_id)
                state = self._job_state(chain.job_id)
                for h in chain.history:
                    if h.get("job_id") == chain.job_id and state is not None:
                        h["state"] = state
            return self._changed(chain)

    def _job_state(self, job_id: str | None) -> str | None:
        get = getattr(self.runner, "get", None)
        if job_id is None or get is None:
            return None
        try:
            return get(job_id).state
        except Exception:
            return None                           # an unknown (trimmed) job

    def on_job_change(self, job) -> None:
        """The runner's on_change hook. Acts only on the final state of the job a running chain waits on; never
        raises into the runner."""
        if getattr(job, "state", None) not in _FINAL_JOB_STATES or getattr(job, "project", None) is None:
            return
        try:
            with self._lock:
                chain = self._chains.get((job.project.get("kind"), job.project.get("name")))
                if chain is None or chain.state != "running" or chain.job_id != job.id:
                    return
                try:
                    self._job_ended(chain, job)
                except Exception as e:
                    chain.state, chain.reason = "failed", str(e) or type(e).__name__
                self._changed(chain)
        except Exception:
            pass

    # the steps
    def _job_ended(self, chain: Chain, job) -> None:
        for h in chain.history:
            if h.get("job_id") == job.id:
                h["state"] = job.state
        if job.state == "failed":
            chain.state, chain.reason = "failed", job.error or "the job failed"
        elif job.state == "cancelled":
            chain.state, chain.reason = "stopped", "the job was cancelled"
        elif chain.stop_requested:
            chain.state, chain.reason = "stopped", "stopped by you"
        else:
            kind, name = chain.project["kind"], chain.project["name"]
            self._advance(chain, self.next_for(kind, name), after=chain.last_command)

    def _advance(self, chain: Chain, step: ChainStep, *, after: str | None) -> None:
        """Lock held. Decide what the chain does with the project's next step: wait, finish, stop as stuck, or
        queue the step's job. `after` is the command that just ran successfully (None on start)."""
        if step.label or step.stage:
            chain.step = step.label or step.stage
        if step.needs_you:
            chain.state, chain.reason, chain.job_id = "waiting", step.why, None
            return
        if step.stage is None:
            chain.state, chain.reason, chain.job_id = "finished", step.why, None
            return
        if step.command is None or step.command not in COMMAND_JOBS:
            chain.state, chain.reason, chain.job_id = "stuck", step.why, None
            return
        if after is not None and step.command == after:
            # the same command again is progress only when its stage's detail moved on, and at most MAX_REPEATS
            # times in a row
            repeats = 0
            for h in reversed(chain.history):
                if h.get("command") != step.command:
                    break
                repeats += 1
            ran = f"{after} ran" if step.why == chain.last_why else f"{after} ran {repeats} times in a row"
            if step.why == chain.last_why or repeats >= MAX_REPEATS:
                chain.state, chain.job_id = "stuck", None
                chain.reason = (f"{ran} and {step.label or step.stage} still has work ({step.why}); "
                                f"check its log, or run it again")
                return
        kind, preset = COMMAND_JOBS[step.command]
        if kind in APPROVE_JOBS.values():             # never: approvals are always yours
            chain.state, chain.reason, chain.job_id = "stuck", f"{step.command} is an approval", None
            return
        job = build_job(self.root, kind, chain.project["kind"], chain.project["name"], {}, dict(preset))
        # Record the job before submitting it: its end may be reported (on the worker thread) before submit
        # returns, and that report waits on this lock until the chain knows the job is its own.
        chain.state, chain.reason, chain.job_id, chain.last_command = "running", None, job.id, step.command
        chain.last_why = step.why
        chain.history.append({"command": step.command, "job_id": job.id, "state": "queued"})
        self.runner.submit(job)
