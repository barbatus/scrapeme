"""Session registry — browser sessions in Redis.

The API creates a pending record with the client's token. The worker that
picks the session up adds the CDP endpoint and marks it ready, then keeps the
record alive until the session is closed or idle.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass

import redis.asyncio as aioredis

from app.settings import settings

SESSION_TTL = 120  # seconds; the worker refreshes it, so a dead worker's sessions expire
SESSION_IDLE_TIMEOUT = 300  # seconds without a connected client before the worker closes it


def session_key(session_id: str) -> str:
    return f"browsersession:{session_id}"


@dataclass
class SessionInfo:
    session_id: str
    status: str  # "pending" | "ready" | "closed"
    token: str
    cdp_ws: str = ""  # context-scoped Foxbridge endpoint, internal to the cluster


class SessionRegistry:
    def __init__(self) -> None:
        self._redis = aioredis.from_url(settings.redis_url, decode_responses=True)

    async def create(self, session_id: str, token: str) -> None:
        key = session_key(session_id)
        await self._redis.hset(key, mapping={"status": "pending", "token": token})
        await self._redis.expire(key, SESSION_TTL)

    async def get(self, session_id: str) -> SessionInfo | None:
        data = await self._redis.hgetall(session_key(session_id))
        if not data:
            return None
        return SessionInfo(
            session_id=session_id,
            status=data.get("status", "pending"),
            token=data.get("token", ""),
            cdp_ws=data.get("cdp_ws", ""),
        )

    async def wait_for_ready(self, session_id: str, timeout: float) -> SessionInfo | None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            info = await self.get(session_id)
            if info and info.status == "ready":
                return info
            await asyncio.sleep(0.5)
        return None

    async def touch(self, session_id: str) -> None:
        """Record client activity; resets the worker's idle timer."""
        await self._redis.hset(session_key(session_id), "last_seen", time.time())

    async def close(self, session_id: str) -> None:
        """Signal the worker to tear the session down (it deletes the record)."""
        key = session_key(session_id)
        await self._redis.hset(key, "status", "closed")
        await self._redis.expire(key, SESSION_TTL)  # in case the worker is already gone

    async def delete(self, session_id: str) -> None:
        await self._redis.delete(session_key(session_id))


session_registry = SessionRegistry()
