"""Celery-based orchestrator that drives Pydantic Graph execution one tick at a time."""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from dataclasses import dataclass
from time import monotonic
from typing import Any, cast

import kombu
from pydantic import BaseModel
from pydantic_graph import End, Graph
from pydantic_graph.nodes import BaseNode

from app.db.models import ExecutionStatus, GraphType
from app.pipeline.graphs.scrape_graph import (
    DispatchScrape,
    ScrapeOutput,
    ScrapeState,
    scrape_graph,
)
from app.pipeline.llm import ModelEnum
from app.pipeline.tasks import tick_graph
from app.services.graph_execution_service import graph_execution_service
from app.settings import settings

logger = logging.getLogger(__name__)

TICK_INTERVAL_SEC: int = 10
STALE_TICK_THRESHOLD_SEC: int = 120


@dataclass(frozen=True)
class GraphConfig:
    state_type: type[BaseModel]
    graph: Graph[ScrapeState, None, ScrapeOutput]
    start_node_type: type[BaseNode[ScrapeState, None, ScrapeOutput]]


GRAPH_REGISTRY: dict[GraphType, GraphConfig] = {
    GraphType.SCRAPE: GraphConfig(
        state_type=ScrapeState,
        graph=scrape_graph,
        start_node_type=DispatchScrape,
    ),
    GraphType.SCRAPE_BULK: GraphConfig(
        state_type=ScrapeState,
        graph=scrape_graph,
        start_node_type=DispatchScrape,
    ),
}


def _tick_task_id(execution_id: str) -> str:
    return f"tick:{execution_id}"


def _resolve_node(config: GraphConfig, node_name: str | None) -> BaseNode[ScrapeState, None, ScrapeOutput]:
    """Resolve a saved node name back to a node instance, or return the start node."""
    if node_name is None:
        return config.start_node_type()
    node_def = config.graph.node_defs.get(node_name)
    if node_def is None:
        raise ValueError(f"Unknown node '{node_name}' in graph")
    return node_def.node()


def create_execution(
    graph_type: str,
    urls: list[str],
    prompt: str | None = None,
    schema_json: dict[str, object] | None = None,
    models: list[ModelEnum] | None = None,
    use_proxy: bool = False,
) -> str:
    """Create a new execution record and return its ID."""
    execution_id = str(uuid.uuid4())
    graph_execution_service.create(
        execution_id,
        graph_type,
        urls=urls,
        prompt=prompt,
        schema_json=schema_json,
        models=[m.value for m in models] if models else None,
        use_proxy=use_proxy,
    )
    return execution_id


def start_graph(execution_id: str) -> None:
    """Initialize graph state and schedule the first tick."""
    status = graph_execution_service.get_status(execution_id)
    if status in (ExecutionStatus.COMPLETED, ExecutionStatus.FAILED):
        return

    execution = graph_execution_service.get(execution_id)

    config = GRAPH_REGISTRY.get(GraphType(execution.graph_type.value))
    if not config:
        raise ValueError(f"Unknown graph type: {execution.graph_type}")

    details: dict[str, Any] = execution.details or {}  # type: ignore[assignment]
    use_proxy: bool = details.get("use_proxy", False)
    model_list: list[str] | None = execution.models  # type: ignore[assignment]
    models: list[ModelEnum] | None = [ModelEnum(m) for m in model_list] if model_list else None

    state = ScrapeState(
        execution_id=execution_id,
        urls=execution.urls,
        prompt=execution.prompt,
        schema_json=execution.schema_json,
        models=models,
        use_proxy=use_proxy,
    )

    start_node_name = config.start_node_type.__name__
    graph_execution_service.start(
        execution_id,
        state_json=state.model_dump(mode="json"),
        current_node=start_node_name,
    )

    from app.pipeline.tasks import tick_graph

    tick_graph.apply_async(
        kwargs={"execution_id": execution_id},
        task_id=_tick_task_id(execution_id),
        queue="admin",
        priority=0,
    )


def tick(execution_id: str) -> dict[str, str | bool | None]:
    """Execute one graph step. State is loaded from / saved to the DB."""
    try:
        status = graph_execution_service.get_status(execution_id)
        if status in (ExecutionStatus.COMPLETED, ExecutionStatus.FAILED):
            logger.info(f"Execution {execution_id} is {status}, skipping tick")
            return {"execution_id": execution_id, "done": True, "skipped": True}

        state_dict, current_node = graph_execution_service.load_state(execution_id)

        # Determine graph config from state
        config: GraphConfig | None = None
        for cfg in GRAPH_REGISTRY.values():
            if cfg.state_type.__name__ == "ScrapeState":
                config = cfg
                break
        if config is None:
            raise ValueError("No graph config found")

        state = cast(ScrapeState, config.state_type.model_validate(state_dict))
        node = _resolve_node(config, current_node)

        node_or_end = asyncio.run(_run_one_step(config.graph, node, state))

        if isinstance(node_or_end, End):
            end_data: ScrapeOutput = node_or_end.data
            result = end_data.model_dump()

            graph_execution_service.save_state(
                execution_id,
                state.model_dump(mode="json"),
                current_node="End",
                current_node_progress=100,
            )

            started_at = graph_execution_service.get_started_at(execution_id)

            elapsed = time.time() - started_at.timestamp() if started_at else 0.0

            graph_execution_service.complete(
                execution_id,
                result=result,
                elapsed_secs=round(elapsed, 2),
            )

            _publish_result(execution_id, result)
            logger.info(f"Execution {execution_id} completed in {elapsed:.1f}s")
            return {"execution_id": execution_id, "done": True}

        next_node_name = type(node_or_end).__name__
        graph_execution_service.save_state(
            execution_id,
            state.model_dump(mode="json"),
            current_node=next_node_name,
            current_node_progress=getattr(state, "current_node_progress", 0),
        )

        tick_graph.apply_async(
            kwargs={"execution_id": execution_id},
            task_id=_tick_task_id(execution_id),
            queue="admin",
            priority=0,
            countdown=TICK_INTERVAL_SEC,
        )

        return {"execution_id": execution_id, "done": False, "next_node": next_node_name}

    except Exception as e:
        logger.exception(f"Tick error for execution {execution_id}")
        graph_execution_service.fail(execution_id, str(e))
        return {"execution_id": execution_id, "done": True, "error": str(e)}


async def _run_one_step(
    graph: Graph[ScrapeState, None, ScrapeOutput],
    start_node: BaseNode[ScrapeState, None, ScrapeOutput],
    state: ScrapeState,
) -> BaseNode[ScrapeState, None, ScrapeOutput] | End[ScrapeOutput]:
    """Run exactly one step of a pydantic graph."""
    async with graph.iter(start_node, state=state) as run:
        t = monotonic()
        next_node = await run.next()
        elapsed = monotonic() - t
        logger.info(
            "graph.tick.step",
            extra={"time_secs": round(elapsed, 2), "next_node": str(next_node)},
        )
        return next_node


def _publish_result(execution_id: str, result: dict[str, object]) -> None:
    """Publish execution result to RabbitMQ for synchronous API consumers."""
    try:
        conn = kombu.Connection(settings.rabbitmq_url)
        with conn.channel() as channel:
            exchange = kombu.Exchange("scrape_results", type="direct", durable=True)
            exchange.declare(channel=channel)
            queue = kombu.Queue(
                f"result:{execution_id}",
                exchange=exchange,
                routing_key=execution_id,
                durable=True,
                message_ttl=86400,
            )
            queue.declare(channel=channel)

            producer = kombu.Producer(channel, exchange=exchange)
            producer.publish(
                json.dumps(result),
                routing_key=execution_id,
                content_type="application/json",
                delivery_mode=2,
            )
        logger.info(f"Published result for execution {execution_id}")
    except Exception as e:
        logger.error(f"Failed to publish result for {execution_id}: {e}")


def recover_stale_executions() -> dict[str, int]:
    """Periodic beat task: re-dispatch ticks for running executions whose tick chain died."""
    stale = graph_execution_service.list_stale_running(STALE_TICK_THRESHOLD_SEC)

    recovered = 0
    for execution in stale:
        logger.warning(f"Recovering stale execution {execution.id}")

        tick_graph.apply_async(
            kwargs={"execution_id": str(execution.id)},
            task_id=_tick_task_id(str(execution.id)),
            queue="admin",
            priority=0,
        )
        recovered += 1

    if recovered:
        logger.info(f"graph.tick.recovery.done recovered={recovered} stale_total={len(stale)}")
    return {"recovered": recovered, "stale_checked": len(stale)}
