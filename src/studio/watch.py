"""Watch the project folders and publish a debounced `project_changed` per project that changed on disk."""
from __future__ import annotations

import asyncio
import fnmatch
import logging
import time
from pathlib import Path
from typing import Callable

from .events import EventHub

DEBOUNCE_S = 0.5
POLL_MS = 100
_FOLDERS = {"films": "film", "stories": "story"}
_IGNORED_NAMES = ("*.tmp*", "*.part.*", "*.lock", ".DS_Store")


def classify(root: Path, path: str | Path) -> tuple[str, str] | None:
    """`("film"|"story", name)` for a path inside a project folder, else None (outside any project, or noise)."""
    try:
        parts = Path(path).relative_to(root).parts
    except ValueError:
        return None
    if len(parts) < 3 or parts[0] not in _FOLDERS or parts[1].startswith("."):
        return None
    inner = parts[2:]
    if ".studio" in inner or any(a == "brain" and b == "log" for a, b in zip(inner, inner[1:])):
        return None
    if any(fnmatch.fnmatch(p, pat) for p in inner for pat in _IGNORED_NAMES):
        return None
    return _FOLDERS[parts[0]], parts[1]


class Debouncer:
    """Collects keys and releases each once it has been quiet for `delay` seconds."""

    def __init__(self, delay: float = DEBOUNCE_S, clock: Callable[[], float] = time.monotonic):
        self.delay, self.clock = delay, clock
        self._last: dict[tuple[str, str], float] = {}

    def touch(self, key: tuple[str, str]) -> None:
        self._last[key] = self.clock()

    def due(self) -> list[tuple[str, str]]:
        now = self.clock()
        ready = [k for k, t in self._last.items() if now - t >= self.delay]
        for k in ready:
            del self._last[k]
        return ready

    def pending(self) -> bool:
        return bool(self._last)


class ProjectWatcher:
    def __init__(self, root: Path, hub: EventHub, *, delay: float = DEBOUNCE_S,
                 clock: Callable[[], float] = time.monotonic):
        self.root, self.hub = Path(root), hub
        self._debounce = Debouncer(delay, clock)
        self._stop: asyncio.Event | None = None
        self._task: asyncio.Task | None = None
        self._watching: list[str] = []

    def _paths(self) -> list[str]:
        return [str(self.root / f) for f in _FOLDERS if (self.root / f).is_dir()]

    def start(self) -> None:
        """Call on the event loop. Does nothing when neither project folder exists."""
        paths = self._paths()
        if not paths or self._task is not None:
            return
        self._watching = paths
        self._stop = asyncio.Event()
        self._task = asyncio.get_running_loop().create_task(self._run(paths))

    async def ensure_watching(self) -> None:
        """Start watching a project folder (films/ or stories/) that appeared after start()."""
        if self._paths() == self._watching and self._task is not None:
            return
        await self.stop()
        self.start()

    async def stop(self) -> None:
        if self._task is None:
            return
        self._stop.set()
        task, self._task = self._task, None
        try:
            await asyncio.wait_for(task, 5)
        except asyncio.TimeoutError:
            task.cancel()

    def note(self, paths) -> None:
        for p in paths:
            key = classify(self.root, p)
            if key is not None:
                self._debounce.touch(key)

    def flush(self) -> None:
        for kind, name in self._debounce.due():
            self.hub.publish("project_changed", {"kind": kind, "name": name})

    async def _run(self, paths: list[str]) -> None:
        from watchfiles import awatch
        try:
            async for changes in awatch(*paths, stop_event=self._stop, yield_on_timeout=True, rust_timeout=POLL_MS,
                                        debounce=50):
                self.note(p for _, p in changes)
                self.flush()
        except Exception:  # a watcher failure must never take the studio down, but must not vanish either
            logging.getLogger(__name__).exception("project watcher stopped; live project_changed events are off")
