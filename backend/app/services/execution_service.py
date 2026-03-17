"""Execution result retrieval from database and RabbitMQ broker."""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

import kombu

from app.db import close_sync_session, get_sync_session
from app.db.models import Execution
from app.settings import settings

logger = logging.getLogger(__name__)


def get_execution(execution_id: str) -> Execution | None:
    """Fetch an execution record from the database."""
    session = get_sync_session()
    try:
        return session.get(Execution, execution_id)
    finally:
        close_sync_session()


def get_result_from_broker(execution_id: str) -> dict[str, Any] | None:
    """Check RabbitMQ for a published result by execution ID."""
    try:
        conn = kombu.Connection(settings.rabbitmq_url)
        with conn.channel() as channel:
            exchange = kombu.Exchange("scrape_results", type="direct", durable=True)
            queue = kombu.Queue(
                f"result:{execution_id}",
                exchange=exchange,
                routing_key=execution_id,
                durable=True,
            )
            queue.declare(channel=channel)

            message = queue.get(no_ack=False)
            if message:
                data: dict[str, Any] = json.loads(message.body or "")
                message.ack()
                return data
    except Exception as e:
        logger.warning(f"Failed to get result from broker for {execution_id}: {e}")

    return None


async def wait_for_result(execution_id: str) -> dict[str, Any]:
    """Subscribe to result queue and await until result arrives (no timeout)."""
    loop = asyncio.get_running_loop()
    future: asyncio.Future[dict[str, Any]] = loop.create_future()

    def consume() -> None:
        try:
            conn = kombu.Connection(settings.rabbitmq_url)
            with conn.channel() as channel:
                exchange = kombu.Exchange("scrape_results", type="direct", durable=True)
                queue = kombu.Queue(
                    f"result:{execution_id}",
                    exchange=exchange,
                    routing_key=execution_id,
                    durable=True,
                    message_ttl=86400,
                )
                queue.declare(channel=channel)

                consumer = kombu.Consumer(channel, queues=[queue], no_ack=False)

                def on_message(body: str | bytes, message: kombu.Message) -> None:
                    data: dict[str, Any] = json.loads(body) if isinstance(body, str | bytes) else body
                    message.ack()
                    loop.call_soon_threadsafe(future.set_result, data)

                consumer.register_callback(on_message)
                consumer.consume()

                while not future.done():
                    conn.drain_events(timeout=5)

        except Exception as e:
            if not future.done():
                loop.call_soon_threadsafe(future.set_exception, e)

    await loop.run_in_executor(None, consume)
    return future.result()
