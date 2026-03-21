"""Execution result retrieval from database and Redis pub/sub."""

from __future__ import annotations

import asyncio
import logging

from pydantic import BaseModel

from app.db import close_sync_session, get_sync_session
from app.db.models import Execution, ExecutionStatus, ScrapeResult
from app.services.redis import get_redis

logger = logging.getLogger(__name__)

RESULT_KEY_PREFIX = "scrape_result:"
RESULT_CHANNEL_PREFIX = "scrape_channel:"
RESULT_TTL_SEC = 4 * 3600  # 4 hours
RESULT_WAIT_TIMEOUT_SEC = 300


class BrokerResult(BaseModel):
    result: ScrapeResult | None = None
    status: ExecutionStatus = ExecutionStatus.RUNNING
    progress: int = 0
    elapsed_secs: float | None = None


def get_execution(execution_id: str) -> Execution | None:
    """Fetch an execution record from the database."""
    session = get_sync_session()
    try:
        return session.get(Execution, execution_id)
    finally:
        close_sync_session()


def publish_progress(
    execution_id: str,
    *,
    status: ExecutionStatus = ExecutionStatus.RUNNING,
    progress: int = 0,
) -> None:
    """Publish a progress update — overrides cached state and notifies subscribers."""
    r = get_redis(decode_responses=True)
    key = f"{RESULT_KEY_PREFIX}{execution_id}"
    channel = f"{RESULT_CHANNEL_PREFIX}{execution_id}"
    payload = BrokerResult(status=status, progress=progress).model_dump_json()
    r.setex(key, RESULT_TTL_SEC, payload)
    r.publish(channel, payload)
    r.close()


def publish_result(
    execution_id: str,
    result: ScrapeResult,
    *,
    elapsed_secs: float | None = None,
) -> None:
    """Publish the final completed result — overrides cached state and notifies subscribers."""
    r = get_redis(decode_responses=True)
    key = f"{RESULT_KEY_PREFIX}{execution_id}"
    channel = f"{RESULT_CHANNEL_PREFIX}{execution_id}"
    payload = BrokerResult(
        result=result,
        status=ExecutionStatus.COMPLETED,
        progress=100,
        elapsed_secs=elapsed_secs,
    ).model_dump_json()
    r.setex(key, RESULT_TTL_SEC, payload)
    r.publish(channel, payload)
    r.close()


def get_result_from_broker(execution_id: str) -> BrokerResult | None:
    """Retrieve the latest cached result/progress from Redis."""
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
    """Subscribe to Redis pub/sub channel and wait for the completed result."""
    loop = asyncio.get_running_loop()

    def blocking_subscribe() -> BrokerResult:
        r = get_redis(decode_responses=True)
        pubsub = r.pubsub()
        channel = f"{RESULT_CHANNEL_PREFIX}{execution_id}"

        try:
            # Check if already completed before subscribing
            cached = r.get(f"{RESULT_KEY_PREFIX}{execution_id}")
            if cached:
                broker = BrokerResult.model_validate_json(cached)
                if broker.status == ExecutionStatus.COMPLETED:
                    return broker

            pubsub.subscribe(channel)

            # Listen for messages until completed or timeout
            for message in pubsub.listen():  # type: ignore[no-untyped-call]
                if message["type"] != "message":
                    continue
                broker = BrokerResult.model_validate_json(message["data"])
                if broker.status in (ExecutionStatus.COMPLETED, ExecutionStatus.FAILED):
                    return broker

            raise TimeoutError(f"No result for {execution_id} within timeout")
        finally:
            pubsub.unsubscribe(channel)
            pubsub.close()
            r.close()

    return await loop.run_in_executor(None, blocking_subscribe)
