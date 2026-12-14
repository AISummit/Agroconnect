"""WebSocket fan-out for live agent activity, order and delivery updates.

The manager keeps a reference to the running event loop so synchronous
services (agents, jobs, webhooks) can publish without owning a loop.
"""
from __future__ import annotations

import asyncio
import json
import logging
from collections import defaultdict
from typing import Any

from fastapi import WebSocket

log = logging.getLogger("agroconnect.realtime")


class ConnectionManager:
    def __init__(self) -> None:
        self._topics: dict[str, set[WebSocket]] = defaultdict(set)
        self._users: dict[str, set[WebSocket]] = defaultdict(set)
        self._lock = asyncio.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    async def connect(self, websocket: WebSocket, *, topics: list[str], user_id: str | None = None) -> None:
        await websocket.accept()
        async with self._lock:
            for topic in topics:
                self._topics[topic].add(websocket)
            if user_id:
                self._users[user_id].add(websocket)

    async def disconnect(self, websocket: WebSocket, *, topics: list[str], user_id: str | None = None) -> None:
        async with self._lock:
            for topic in topics:
                self._topics[topic].discard(websocket)
            if user_id:
                self._users[user_id].discard(websocket)

    async def _send(self, connections: set[WebSocket], message: dict[str, Any]) -> None:
        dead = []
        payload = json.dumps(message, default=str)
        for ws in list(connections):
            try:
                await ws.send_text(payload)
            except Exception:
                dead.append(ws)
        for ws in dead:
            for topic_set in self._topics.values():
                topic_set.discard(ws)
            for user_set in self._users.values():
                user_set.discard(ws)

    async def broadcast(self, topic: str, message: dict[str, Any]) -> None:
        await self._send(self._topics.get(topic, set()), message)

    async def send_user(self, user_id: str, message: dict[str, Any]) -> None:
        await self._send(self._users.get(user_id, set()), message)

    def publish(self, topic: str, message: dict[str, Any]) -> None:
        """Publish from synchronous code; no-op when no loop is running."""
        if self._loop is None or self._loop.is_closed():
            return
        try:
            asyncio.run_coroutine_threadsafe(self.broadcast(topic, message), self._loop)
        except Exception:  # pragma: no cover - realtime is best effort
            log.debug("realtime publish failed", exc_info=True)

    def publish_user(self, user_id: str, message: dict[str, Any]) -> None:
        if self._loop is None or self._loop.is_closed():
            return
        try:
            asyncio.run_coroutine_threadsafe(self.send_user(user_id, message), self._loop)
        except Exception:  # pragma: no cover
            log.debug("realtime user publish failed", exc_info=True)


manager = ConnectionManager()


TOPIC_AGENTS = "agents"
TOPIC_MARKET = "market"
TOPIC_ORDERS = "orders"
TOPIC_DELIVERIES = "deliveries"
TOPIC_ALERTS = "alerts"
