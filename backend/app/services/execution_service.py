"""Execution result retrieval from database and Redis pub/sub."""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

from redis import Redis

from app.db import close_sync_session, get_sync_session
from app.db.models import Execution
from app.settings import settings

logger = logging.getLogger(__name__)

RESULT_KEY_PREFIX = "scrape_result:"
RESULT_TTL_SEC = 4 * 3600  # 4 hours
RESULT_WAIT_TIMEOUT_SEC = 300


def redis() -> Redis[str]:
    return Redis.from_url(settings.redis_url, decode_responses=True)


def get_execution(execution_id: str) -> Execution | None:
    """Fetch an execution record from the database."""
    session = get_sync_session()
    try:
        return session.get(Execution, execution_id)
    finally:
        close_sync_session()


def publish_result(execution_id: str, result: dict[str, Any]) -> None:
    """Push execution result to a Redis list (for BLPOP) and store with TTL."""
    r = redis()
    key = f"{RESULT_KEY_PREFIX}{execution_id}"
    payload = json.dumps(result)
    r.setex(key, RESULT_TTL_SEC, payload)
    r.rpush(f"{key}:notify", payload)
    r.expire(f"{key}:notify", RESULT_TTL_SEC)
    r.close()


def get_result_from_broker(execution_id: str) -> dict[str, Any] | None:
    """Retrieve a cached result from Redis by execution ID."""
    try:
        r = redis()
        raw = r.get(f"{RESULT_KEY_PREFIX}{execution_id}")
        r.close()
        if raw:
            data: dict[str, Any] = json.loads(raw)
            return data
    except Exception as e:
        logger.warning(f"Failed to get result from Redis for {execution_id}: {e}")
    return None


async def wait_for_result(execution_id: str) -> dict[str, Any]:
    """Block on Redis BLPOP for the specific execution result."""
    loop = asyncio.get_running_loop()

    def blocking_wait() -> dict[str, Any]:
        r = redis()
        key = f"{RESULT_KEY_PREFIX}{execution_id}:notify"
        try:
            item = r.blpop(key, timeout=RESULT_WAIT_TIMEOUT_SEC)
            if item is None:
                raise TimeoutError(f"No result for {execution_id} within {RESULT_WAIT_TIMEOUT_SEC}s")
            result: dict[str, Any] = json.loads(item[1])
            return result
        finally:
            r.close()

    return await loop.run_in_executor(None, blocking_wait)
