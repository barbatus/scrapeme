"""Execution result retrieval from database and Redis pub/sub."""

from __future__ import annotations

import asyncio
import logging

from pydantic import BaseModel

from app.db import close_sync_session, get_sync_session
from app.db.models import Execution, ScrapeResult
from app.services.redis import get_redis

logger = logging.getLogger(__name__)

RESULT_KEY_PREFIX = "scrape_result:"
RESULT_TTL_SEC = 4 * 3600  # 4 hours
RESULT_WAIT_TIMEOUT_SEC = 300


class BrokerResult(BaseModel):
    result: ScrapeResult
    status: str = "completed"
    progress: int = 100
    elapsed_secs: float | None = None


def get_execution(execution_id: str) -> Execution | None:
    """Fetch an execution record from the database."""
    session = get_sync_session()
    try:
        return session.get(Execution, execution_id)
    finally:
        close_sync_session()


def publish_result(
    execution_id: str,
    result: ScrapeResult,
    *,
    elapsed_secs: float | None = None,
    status: str = "completed",
    progress: int = 100,
) -> None:
    """Push execution result to a Redis list (for BLPOP) and store with TTL."""
    r = get_redis(decode_responses=True)
    key = f"{RESULT_KEY_PREFIX}{execution_id}"
    payload = BrokerResult(
        result=result,
        status=status,
        progress=progress,
        elapsed_secs=elapsed_secs,
    ).model_dump_json()
    r.setex(key, RESULT_TTL_SEC, payload)
    r.rpush(f"{key}:notify", payload)
    r.expire(f"{key}:notify", RESULT_TTL_SEC)
    r.close()


def get_result_from_broker(execution_id: str) -> BrokerResult | None:
    """Retrieve a cached result from Redis by execution ID."""
    try:
        r = get_redis(decode_responses=True)
        raw = r.get(f"{RESULT_KEY_PREFIX}{execution_id}")
        r.close()
        if raw:
            return BrokerResult.model_validate_json(raw)
    except Exception as e:
        logger.warning(f"Failed to get result from Redis for {execution_id}: {e}")
    return None


async def wait_for_result(execution_id: str) -> BrokerResult:
    """Block on Redis BLPOP for the specific execution result."""
    loop = asyncio.get_running_loop()

    def blocking_wait() -> BrokerResult:
        r = get_redis(decode_responses=True)
        key = f"{RESULT_KEY_PREFIX}{execution_id}:notify"
        try:
            item = r.blpop(key, timeout=RESULT_WAIT_TIMEOUT_SEC)
            if item is None:
                raise TimeoutError(f"No result for {execution_id} within {RESULT_WAIT_TIMEOUT_SEC}s")
            return BrokerResult.model_validate_json(item[1])
        finally:
            r.close()

    return await loop.run_in_executor(None, blocking_wait)
