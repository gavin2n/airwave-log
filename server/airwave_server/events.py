from __future__ import annotations

import asyncio
import json
from typing import Any


class EventBroker:
    """In-process pub/sub broker for Server-Sent Events (SSE) live updates."""

    def __init__(self) -> None:
        self._subscribers: set[asyncio.Queue[str]] = set()
        self._loop: asyncio.AbstractEventLoop | None = None

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def subscribe(self) -> asyncio.Queue[str]:
        q: asyncio.Queue[str] = asyncio.Queue(maxsize=64)
        self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[str]) -> None:
        self._subscribers.discard(q)

    def _put_nowait(self, payload: str) -> None:
        for q in list(self._subscribers):
            try:
                q.put_nowait(payload)
            except asyncio.QueueFull:
                try:
                    q.get_nowait()
                    q.put_nowait(payload)
                except Exception:
                    pass

    def publish(self, event_type: str, data: dict[str, Any]) -> None:
        """Thread-safe broadcast callable from sync FastAPI routes or async tasks."""
        if not self._subscribers:
            return
        payload = f"event: {event_type}\ndata: {json.dumps(data)}\n\n"
        loop = self._loop
        if loop is None:
            return
        try:
            running = asyncio.get_running_loop()
            if running is loop:
                self._put_nowait(payload)
                return
        except RuntimeError:
            pass
        loop.call_soon_threadsafe(self._put_nowait, payload)


broker = EventBroker()
