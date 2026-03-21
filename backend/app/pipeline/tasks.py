"""Celery task definitions for graph orchestration and LLM extraction."""

from __future__ import annotations

import asyncio
import logging
from time import monotonic
from typing import Any

from celery import shared_task
from pydantic import BaseModel

from app.pipeline.llm import ModelEnum
from app.pipeline.usage import TaskUsage

logger = logging.getLogger(__name__)


class BatchExtractionItem(BaseModel):
    result: dict[str, Any] | str | None = None


class BatchExtractionResult(BaseModel):
    urls: list[str]
    results: list[BatchExtractionItem]
    usage: TaskUsage = TaskUsage()
    elapsed_secs: float | None = None


@shared_task(name="app.pipeline.tasks.run_batch_extraction", bind=True, max_retries=1)
def run_batch_extraction(
    self: object,
    batch_pages: list[dict[str, Any]],
    prompt: str,
    models: list[ModelEnum],
    schema: dict[str, Any] | None = None,
) -> dict[str, Any]:
    from app.pipeline.agents.extractor import ExtractionBatch, PageContent, extract_batch

    pages = [PageContent(**p) for p in batch_pages]
    batch = ExtractionBatch(pages=pages, token_count=sum(p.token_count for p in pages), is_full=False)

    logger.info(f"Running batch extraction for {len(pages)} URLs")
    start = monotonic()
    extractions, usage = asyncio.run(extract_batch(batch, prompt, models, schema))
    elapsed_secs = round(monotonic() - start, 2)
    return {
        "urls": batch.urls,
        "results": [e.model_dump() for e in extractions],
        "usage": usage.model_dump(),
        "elapsed_secs": elapsed_secs,
    }


@shared_task(name="app.pipeline.tasks.start_graph", bind=True)
def start_graph(self: object, execution_id: str) -> None:
    from app.pipeline.orchestrator import start_graph

    logger.info(f"Starting graph for execution {execution_id}")
    start_graph(execution_id)


@shared_task(name="app.pipeline.tasks.tick_graph", bind=True)
def tick_graph(self: object, execution_id: str) -> dict[str, Any]:
    from app.pipeline.orchestrator import tick

    logger.info(f"Tick for execution {execution_id}")
    return tick(execution_id)


@shared_task(name="app.pipeline.tasks.recover_stale_ticks")
def recover_stale_ticks() -> dict[str, int]:
    from app.pipeline.orchestrator import recover_stale_executions

    return recover_stale_executions()
