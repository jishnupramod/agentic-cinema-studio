"""Server-sent events: a small thread-safe fan-out hub and the `GET /api/events` stream."""
from __future__ import annotations

import asyncio
import json
from typing import AsyncIterator

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse

PING_INTERVAL_S = 15.0
QUEUE_SIZE = 256

router = APIRouter()


class EventHub:
    """Fans `(event, data)` pairs out to subscriber queues. `publish` may be called from any thread; delivery
    happens on the event loop captured by `bind`. A publish before `bind` (or after the loop is closed) is a
    silent no-op: nobody can be subscribed yet, so nothing is lost."""

    def __init__(self) -> None:
        self._loop: asyncio.AbstractEventLoop | None = None
        self._subscribers: set[asyncio.Queue] = set()

    def bind(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def subscribe(self) -> asyncio.Queue:
        """Call on the event loop. The queue yields `(event, data)` tuples, and `None` once the hub closes."""
        q: asyncio.Queue = asyncio.Queue(maxsize=QUEUE_SIZE)
        self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        self._subscribers.discard(q)

    def publish(self, event: str, data: dict) -> None:
        self._post(lambda: self._deliver((event, data)))

    def close(self) -> None:
        """End every open stream (used on shutdown so the server need not wait for clients)."""
        self._post(lambda: self._deliver(None))

    def _post(self, fn) -> None:
        loop = self._loop
        if loop is None:
            return
        try:
            loop.call_soon_threadsafe(fn)
        except RuntimeError:  # loop already closed
            pass

    def _deliver(self, item) -> None:
        for q in list(self._subscribers):
            try:
                q.put_nowait(item)
            except asyncio.QueueFull:
                pass  # a stalled client misses events rather than blocking the rest


def frame(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


async def stream(hub: EventHub) -> AsyncIterator[str]:
    q = hub.subscribe()
    try:
        yield ": connected\n\n"
        while True:
            try:
                item = await asyncio.wait_for(q.get(), PING_INTERVAL_S)
            except asyncio.TimeoutError:
                yield frame("ping", {})
                continue
            if item is None:
                return
            yield frame(*item)
    finally:
        hub.unsubscribe(q)


@router.get("/api/events")
async def events(request: Request):
    return StreamingResponse(stream(request.app.state.hub), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
