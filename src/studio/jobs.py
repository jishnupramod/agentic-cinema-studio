"""Slow work as queued CLI subprocesses: a fixed table of job kinds, validated targets, and a one-at-a-time runner
that persists its history under `<root>/.studio/jobs/` (or another `jobs_dir`)."""
from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Literal

from filmkit.project import ProjectError
from pydantic import BaseModel
from storykit.publish.model import load_publish

from .projects import NotFound, find, load_film_readonly, load_story

JobState = Literal["queued", "running", "done", "failed", "cancelled"]
KEEP = 200
TAIL_LINES = 20
KILL_AFTER_S = 5.0
NOTIFY_EVERY_S = 1.0
_TARGET_IDS = ("shot", "beat", "cue", "cid", "token")


class BadJob(Exception):
    """A job request the server will not queue (unknown kind, bad or unknown target)."""


class Job(BaseModel):
    id: str
    kind: str
    project: dict | None = None
    target: dict
    label: str
    argv: list[str]
    state: JobState = "queued"
    created: float
    started: float | None = None
    finished: float | None = None
    options: dict = {}
    exit_code: int | None = None
    log_tail: list[str] = []
    error: str | None = None


@dataclass(frozen=True)
class JobSpec:
    tool: Literal["film", "story"]
    project_kind: Literal["film", "story"]
    args: Callable[[dict, dict], list[str]]      # (target, options) -> the subcommand and its arguments
    target_keys: tuple[str, ...]
    label: Callable[[dict], str]
    options: dict[str, tuple[str, ...]] = field(default_factory=dict)   # name -> allowed values; first is default
    project_arg: Literal["flag", "positional"] = "flag"                  # "-p <path>" or a trailing <path>


def _spec(tool, pk, keys, args, label, options=None, project_arg="flag") -> JobSpec:
    return JobSpec(tool, pk, args, tuple(keys), label, dict(options or {}), project_arg)


def _stage(tool, pk, args, label, options=None, project_arg="flag") -> JobSpec:
    """A whole-stage job: no target, constant label."""
    return _spec(tool, pk, [], lambda t, o: list(args), lambda t: label, options, project_arg)


JOB_TABLE: dict[str, JobSpec] = {
    "film.keyframe": _spec("film", "film", ["shot"], lambda t, o: ["keyframes", t["shot"], "--takes", "1"],
                           lambda t: f"New keyframe for {t['shot']}"),
    "film.video": _spec("film", "film", ["shot"], lambda t, o: ["videos", t["shot"], "--takes", "1"],
                        lambda t: f"New video for {t['shot']}"),
    "film.review_keyframe": _spec("film", "film", ["shot"],
                                  lambda t, o: ["review", t["shot"], "--kind", "keyframe"],
                                  lambda t: f"Review the keyframe for {t['shot']}"),
    "film.review_video": _spec("film", "film", ["shot"], lambda t, o: ["review", t["shot"], "--kind", "video"],
                               lambda t: f"Review the video for {t['shot']}"),
    "film.dialogue": _spec("film", "film", ["shot"], lambda t, o: ["dialogue", t["shot"]],
                           lambda t: f"Dialogue for {t['shot']}"),
    "film.sheets": _spec("film", "film", ["token"], lambda t, o: ["sheets", "draw", t["token"]],
                         lambda t: f"Reference sheet for {t['token']}"),
    "film.audition": _spec("film", "film", ["cid"], lambda t, o: ["voices", "audition", t["cid"]],
                           lambda t: f"Voice audition for {t['cid']}"),
    "film.draft_voice": _spec("film", "film", ["cid"], lambda t, o: ["voices", "draft", t["cid"]],
                              lambda t: f"Voice draft for {t['cid']}"),
    "film.sound": _spec("film", "film", ["cue"], lambda t, o: ["sound", "reroll", t["cue"]],
                        lambda t: f"New sound for {t['cue']}"),
    "film.preview": _spec("film", "film", [], lambda t, o: ["preview"], lambda t: "Film preview"),
    "story.image": _spec("story", "story", ["beat"], lambda t, o: ["reroll", t["beat"], "--image"],
                         lambda t: f"New picture for {t['beat']}"),
    "story.line": _spec("story", "story", ["beat", "line"],
                        lambda t, o: ["reroll", t["beat"], "--line", str(t["line"])],
                        lambda t: f"New voice for {t['beat']} line {t['line']}"),
    "story.music": _spec("story", "story", ["cue"], lambda t, o: ["reroll", t["cue"], "--music"],
                         lambda t: f"New music for {t['cue']}"),
    "story.sound": _spec("story", "story", ["cue"], lambda t, o: ["reroll", t["cue"], "--sound"],
                         lambda t: f"New sound for {t['cue']}"),
    "story.sheets": _spec("story", "story", ["cid"], lambda t, o: ["cast", t["cid"], "--no-voices"],
                          lambda t: f"Reference sheet for {t['cid']}"),
    "story.audition": _spec("story", "story", ["cid"], lambda t, o: ["cast", t["cid"], "--no-sheets"],
                            lambda t: f"Voice audition for {t['cid']}"),
    "story.render_preview": _spec("story", "story", [], lambda t, o: ["render", "--preview"],
                                  lambda t: "Render preview"),
    "story.render": _spec("story", "story", [], lambda t, o: ["render"], lambda t: "Render"),

    "film.breakdown": _spec("film", "film", [],
                            lambda t, o: ["breakdown", "--mode", o["mode"], "--pace", o["pace"]],
                            lambda t: "Breakdown",
                            {"mode": ("auto", "scenes", "single"), "pace": ("normal", "sparse", "dense")}),
    "film.sheets_draw": _stage("film", "film", ["sheets", "draw"], "Draw reference sheets"),
    "film.voices_draft": _stage("film", "film", ["voices", "draft", "--pending"], "Draft voices"),
    "film.voices_audition": _stage("film", "film", ["voices", "audition", "--pending"], "Audition voices"),
    "film.dialogue_all": _stage("film", "film", ["dialogue"], "Dialogue"),
    "film.direct_keyframes": _stage("film", "film", ["direct", "keyframes"], "Keyframes"),
    "film.direct_videos": _stage("film", "film", ["direct", "videos"], "Videos"),
    "film.approve_recommended": _stage("film", "film", ["approve", "--recommended"],
                                       "Approve recommended takes"),
    "film.sheets_approve_recommended": _stage("film", "film", ["sheets", "approve", "--recommended"],
                                              "Approve recommended sheets"),
    "film.sound_plan": _stage("film", "film", ["sound", "plan"], "Plan sound"),
    "film.sound_make": _stage("film", "film", ["sound", "make"], "Make sound"),
    "film.export": _stage("film", "film", ["export"], "Export for Resolve"),
    "story.write": _stage("story", "story", ["write"], "Write the script"),
    "story.board": _spec("story", "story", [],
                         lambda t, o: ["board", *(["--fresh"] if o["mode"] == "fresh" else [])],
                         lambda t: "Storyboard", {"mode": ("keep", "fresh")}),
    "story.cast_all": _stage("story", "story", ["cast"], "Cast sheets and voices"),
    "story.voice": _stage("story", "story", ["voice"], "Voice the lines"),
    "story.revoice": _stage("story", "story", ["revoice"], "Re-voice with Qwen3"),
    "story.music_all": _stage("story", "story", ["music"], "Music"),
    "story.sound_all": _stage("story", "story", ["sound"], "Sound"),
    "story.images": _stage("story", "story", ["images"], "Pictures"),
    "story.export": _stage("story", "story", ["export"], "Export for Resolve"),
    "story.auto": _stage("story", "story", ["auto"], "Auto (decides picks itself)", project_arg="positional"),
    "story.publish": _spec("story", "story", [],
                           lambda t, o: ["publish", *(["--redraft"] if o["redraft"] == "true" else [])],
                           lambda t: "Publish kit", {"redraft": ("false", "true")}),
    "story.thumbnail_redo": _spec("story", "story", ["n", "shape"],
                                  lambda t, o: ["publish", "--redo", t["n"], *(["--cover"] if t["shape"] == "cover"
                                                                               else [])],
                                  lambda t: f"Redo {t['shape']} {t['n']} with GPU"),
    "story.thumbnail_accept": _spec("story", "story", ["n", "shape"],
                                    lambda t, o: ["publish", "--accept", t["n"], *(["--cover"] if t["shape"] == "cover"
                                                                                   else [])],
                                    lambda t: f"Accept {t['shape']} {t['n']}"),
}


# --- building and validating a job ---------------------------------------------------------------------------------

def _need(cond: bool, message: str) -> None:
    if not cond:
        raise BadJob(message)


def _validate_film(ref, kind: str, target: dict) -> None:
    from filmkit import sheets
    from .views import sound as sound_views
    p = load_film_readonly(ref)
    if "shot" in target:
        _need(target["shot"] in {s.id for s in p.shots}, f"no shot '{target['shot']}'")
    elif "token" in target:
        try:
            sheets.resolve(p, target["token"])
        except ProjectError as e:
            raise BadJob(str(e)) from e
    elif "cid" in target:
        _need(target["cid"] in p.characters, f"no character '{target['cid']}'")
    elif "cue" in target:
        ids = {c.id for c in sound_views.film_sound(ref, p).cues}
        _need(target["cue"] in ids, f"no sound cue '{target['cue']}'")


def _validate_story(ref, kind: str, target: dict) -> None:
    from .views import sound as sound_views
    p = load_story(ref)
    if "beat" in target:
        board = p.storyboard()
        beat = next((b for b in board.beats if b.id == target["beat"]), None) if board else None
        _need(beat is not None, f"no beat '{target['beat']}'")
        if kind == "story.image":
            _need(beat.kind == "image", f"beat '{beat.id}' is a card, not a picture")
        if "line" in target:
            n = len(beat.lines)
            _need(1 <= target["line"] <= n, f"beat '{beat.id}' has no line {target['line']} (it has {n})")
    elif "cue" in target:
        cues = sound_views.story_music(ref, p).cues if kind == "story.music" else sound_views.story_sound(ref, p).cues
        _need(target["cue"] in {c.id for c in cues}, f"no {kind.split('.')[1]} cue '{target['cue']}'")
    elif "cid" in target:
        _need(target["cid"] in p.cast(), f"no cast member '{target['cid']}'")
    elif "n" in target:                               # only the thumbnail jobs take an `n`
        _need(target["shape"] in ("thumbnail", "cover"), "shape must be thumbnail or cover")
        plan = load_publish(p)
        _need(plan is not None, "no publish.yaml yet — run Publish first")
        _need(target["n"] in {str(i) for i in range(1, len(plan.thumbnails) + 1)},
              f"there are {len(plan.thumbnails)} thumbnails")


def build_job(root: Path, kind: str, project_kind: str, name: str, target: dict,
              options: dict | None = None) -> Job:
    """Validate a request against the fixed table and the loaded project and return a queued-to-be Job.
    Raises BadJob (400) for a bad request, NotFound (404) for a project that does not exist."""
    spec = JOB_TABLE.get(kind)
    _need(spec is not None, f"unknown job '{kind}'")
    _need(isinstance(target, dict), "target must be an object")
    _need(project_kind == spec.project_kind, f"job '{kind}' is for a {spec.project_kind} project")
    _need(set(target) == set(spec.target_keys),
          f"job '{kind}' takes target {{{', '.join(spec.target_keys)}}}, got {{{', '.join(sorted(target))}}}")
    for key, value in target.items():
        if key == "line":
            _need(isinstance(value, int) and not isinstance(value, bool) and value >= 1,
                  "line must be a whole number from 1")
        else:
            _need(isinstance(value, str) and bool(value) and not value.startswith("-"), f"bad {key}")
    options = {} if options is None else options
    _need(isinstance(options, dict), "options must be an object")
    for key, value in options.items():
        _need(key in spec.options, f"job '{kind}' has no option '{key}'")
        _need(isinstance(value, str) and value in spec.options[key],
              f"option '{key}' must be one of {', '.join(spec.options[key])}")
    options = {k: options.get(k, vals[0]) for k, vals in spec.options.items()}
    ref = find(root, project_kind, name)
    (_validate_film if project_kind == "film" else _validate_story)(ref, kind, target)
    where = [str(ref.path)] if spec.project_arg == "positional" else ["-p", str(ref.path)]
    argv = [sys.executable, "-m", "acs", spec.tool, *spec.args(target, options), *where]
    return Job(id="j" + uuid.uuid4().hex[:12], kind=kind, project={"kind": project_kind, "name": name},
               target=dict(target), options=options, label=spec.label(target), argv=argv, created=time.time())


# --- the runner ----------------------------------------------------------------------------------------------------

_ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")


def strip_ansi(text: str) -> str:
    return _ANSI.sub("", text)


def job_env() -> dict[str, str]:
    """The environment for a job: plain text logs (rich would otherwise colour them on FORCE_COLOR)."""
    env = {k: v for k, v in os.environ.items() if k not in ("FORCE_COLOR", "CLICOLOR_FORCE")}
    return env | {"NO_COLOR": "1", "COLUMNS": "120"}


def _tail_of(path: Path, n: int = TAIL_LINES) -> list[str]:
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - 32768))
            data = f.read()
    except OSError:
        return []
    lines = re.split(r"[\r\n]+", strip_ansi(data.decode("utf-8", "replace")))
    while lines and not lines[-1].strip():
        lines.pop()
    return lines[-n:]


class JobRunner:
    def __init__(self, root: Path, *, on_change: Callable[[Job], None] | None = None, jobs_dir: str = ".studio/jobs"):
        self.root, self.on_change = Path(root), on_change
        self._dir = self.root / jobs_dir
        self._lock = threading.RLock()
        self._wake = threading.Condition(self._lock)
        self._jobs: list[Job] = self._load()          # oldest first
        self._thread: threading.Thread | None = None
        self._stopping = False
        self._current: str | None = None
        self._proc: subprocess.Popen | None = None
        self._cancelling = False
        self._kill_at: float | None = None

    # persistence
    def _load(self) -> list[Job]:
        try:
            data = json.loads((self._dir / "index.json").read_text(encoding="utf-8"))
            return [Job.model_validate(d) for d in reversed(data)]
        except (OSError, ValueError):
            return []

    def _persist(self) -> None:
        """Called with the lock held. Keeps the newest KEEP jobs (never dropping unfinished ones)."""
        extra = len(self._jobs) - KEEP
        if extra > 0:
            drop = [j for j in self._jobs if j.state not in ("queued", "running")][:extra]
            for j in drop:
                self._jobs.remove(j)
                (self._dir / f"{j.id}.log").unlink(missing_ok=True)
        self._dir.mkdir(parents=True, exist_ok=True)
        tmp = self._dir / "index.json.tmp"
        tmp.write_text(json.dumps([j.model_dump() for j in reversed(self._jobs)], indent=1), encoding="utf-8")
        os.replace(tmp, self._dir / "index.json")

    def _notify(self, job: Job) -> None:
        if self.on_change is not None:
            try:
                self.on_change(job.model_copy(deep=True))
            except Exception:
                pass

    # lifecycle
    def start(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            changed = []
            for j in self._jobs:
                if j.state == "running":
                    j.state, j.error, j.finished = "failed", "studio restarted", time.time()
                    changed.append(j)
            if changed:
                self._persist()
            self._stopping = False
            self._thread = threading.Thread(target=self._work, name="studio-jobs", daemon=True)
            self._thread.start()
        for j in changed:
            self._notify(j)

    def stop(self) -> None:
        with self._lock:
            thread, self._stopping = self._thread, True
            self._signal_current(signal.SIGTERM)
            self._wake.notify_all()
        if thread is not None:
            thread.join(timeout=KILL_AFTER_S + 5)
        with self._lock:
            if self._thread is not None and not self._thread.is_alive():
                self._thread = None

    # public API
    def submit(self, job: Job) -> Job:
        with self._lock:
            job.state = "queued"
            self._jobs.append(job)
            self._persist()
            self._wake.notify_all()
            snap = job.model_copy(deep=True)
        self._notify(snap)
        return snap

    def jobs(self) -> list[Job]:
        with self._lock:
            return [j.model_copy(deep=True) for j in reversed(self._jobs)][:KEEP]

    def get(self, job_id: str) -> Job:
        with self._lock:
            return self._find(job_id).model_copy(deep=True)

    def _find(self, job_id: str) -> Job:
        for j in self._jobs:
            if j.id == job_id:
                return j
        raise NotFound(f"no job '{job_id}'")

    def log(self, job_id: str) -> str:
        self.get(job_id)
        try:
            return (self._dir / f"{job_id}.log").read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""

    def cancel(self, job_id: str) -> Job:
        with self._lock:
            job = self._find(job_id)
            if job.state == "queued":
                job.state, job.finished = "cancelled", time.time()
                self._persist()
                changed = True
            elif job.state == "running" and job.id == self._current:
                self._cancelling = True
                self._signal_current(signal.SIGTERM)
                changed = False
            else:
                changed = False
            snap = job.model_copy(deep=True)
        if changed:
            self._notify(snap)
        return snap

    def running_targets(self, kind: str, name: str) -> set[str]:
        with self._lock:
            return {str(v) for j in self._jobs if j.state in ("queued", "running")
                    and j.project is not None and j.project == {"kind": kind, "name": name}
                    for k, v in j.target.items() if k in _TARGET_IDS}

    def busy(self, kind: str, name: str) -> bool:
        """Whether any job on this project is queued or running."""
        with self._lock:
            return any(j.state in ("queued", "running") and j.project == {"kind": kind, "name": name}
                       for j in self._jobs)

    # worker
    def _signal_current(self, sig: int) -> None:
        """Lock held. Signal the running job's process group; arm the SIGKILL deadline after a SIGTERM."""
        proc = self._proc
        if proc is None or proc.poll() is not None:
            return
        try:
            os.killpg(proc.pid, sig)
        except (ProcessLookupError, PermissionError):
            return
        if sig == signal.SIGTERM and self._kill_at is None:
            self._kill_at = time.monotonic() + KILL_AFTER_S

    def _work(self) -> None:
        while True:
            with self._lock:
                while not self._stopping and not any(j.state == "queued" for j in self._jobs):
                    self._wake.wait()
                if self._stopping:
                    return
                job = next(j for j in self._jobs if j.state == "queued")
                job.state, job.started = "running", time.time()
                self._current, self._cancelling, self._kill_at = job.id, False, None
            try:
                with self._lock:
                    self._persist()
                    snap = job.model_copy(deep=True)
                self._notify(snap)
                self._execute(job)
            except Exception as e:  # the worker must outlive any one job
                self._abort(job, f"{type(e).__name__}: {e}")

    def _abort(self, job: Job, text: str) -> None:
        """An unexpected error while running or recording a job: stop its process, mark it failed, go on."""
        with self._lock:
            proc = self._proc
            if proc is not None and proc.poll() is None:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    pass
            job.state, job.error, job.finished = "failed", text, time.time()
            self._current, self._proc, self._cancelling, self._kill_at = None, None, False, None
            try:
                self._persist()
            except Exception:
                pass
            snap = job.model_copy(deep=True)
        self._notify(snap)

    def _execute(self, job: Job) -> None:
        log_path = self._dir / f"{job.id}.log"
        proc, error = None, None
        try:
            with open(log_path, "wb") as log:
                proc = subprocess.Popen(job.argv, cwd=self._cwd(job), stdin=subprocess.DEVNULL,
                                        stdout=log, stderr=subprocess.STDOUT, start_new_session=True,
                                        env=job_env())
                with self._lock:
                    self._proc = proc
                    if self._cancelling or self._stopping:
                        self._signal_current(signal.SIGTERM)
                last = time.monotonic()
                while True:
                    try:
                        proc.wait(timeout=0.1)
                        break
                    except subprocess.TimeoutExpired:
                        pass
                    with self._lock:
                        if self._kill_at is not None and time.monotonic() >= self._kill_at:
                            try:
                                os.killpg(proc.pid, signal.SIGKILL)
                            except (ProcessLookupError, PermissionError):
                                pass
                            self._kill_at = None
                    if time.monotonic() - last >= NOTIFY_EVERY_S:
                        last = time.monotonic()
                        with self._lock:
                            job.log_tail = _tail_of(log_path)
                            snap = job.model_copy(deep=True)
                        self._notify(snap)
        except OSError as e:
            error = str(e)
        self._finish(job, proc, error, _tail_of(log_path))

    def _cwd(self, job: Job) -> str | None:
        if job.project is None:
            return str(self.root)
        try:
            return str(find(self.root, job.project["kind"], job.project["name"]).path)
        except NotFound:
            return None

    def _finish(self, job: Job, proc, error: str | None, tail: list[str]) -> None:
        with self._lock:
            code = proc.returncode if proc is not None else None
            job.finished, job.exit_code, job.log_tail = time.time(), code, tail
            last_line = next((ln for ln in reversed(tail) if ln.strip()), None)
            if code == 0:
                job.state = "done"
            elif self._cancelling:
                job.state = "cancelled"
            elif self._stopping:
                job.state, job.error = "failed", "studio stopped"
            else:
                job.state, job.error = "failed", error or last_line or f"exit {code}"
            self._current, self._proc, self._cancelling, self._kill_at = None, None, False, None
            self._persist()
            snap = job.model_copy(deep=True)
        self._notify(snap)
