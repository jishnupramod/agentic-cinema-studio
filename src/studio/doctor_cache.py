"""The doctor's results, kept for 30 s per target so pages and Run tabs don't re-run slow checks on every load."""
from __future__ import annotations

import threading
import time
from typing import Callable

TTL_S = 30.0


class DoctorCache:
    def __init__(self, ttl: float = TTL_S, clock: Callable[[], float] = time.monotonic):
        self.ttl, self.clock = ttl, clock
        self._lock = threading.Lock()
        self._items: dict[str, tuple[float, list[dict]]] = {}
        self._generation = 0

    def get(self, key: str, compute: Callable[[], list[dict]], fresh: bool = False) -> list[dict]:
        with self._lock:
            hit = self._items.get(key)
            if hit and not fresh and self.clock() - hit[0] < self.ttl:
                return hit[1]
            generation = self._generation
        value = compute()
        with self._lock:
            if generation == self._generation:      # a clear() during compute makes this result stale
                self._items[key] = (self.clock(), value)
        return value

    def clear(self) -> None:
        with self._lock:
            self._items.clear()
            self._generation += 1
