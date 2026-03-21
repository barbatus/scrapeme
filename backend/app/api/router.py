"""FastAPI API endpoints for scraping and execution tracking."""

from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException

import app.pipeline.worker  # noqa: F401 — must init Celery apps before
from app.db.models import GraphType, ScrapeResponseItem, ScrapeResult
from app.pipeline.orchestrator import create_execution
from app.pipeline.tasks import start_graph
from app.services.execution_service import get_execution, get_result_from_broker, wait_for_result

from .schemas import (
    ExecutionStatusResponse,
    ScrapeItemStatsResponse,
    ScrapeRequest,
    ScrapeResponse,
    ScrapeResponseItemResponse,
    ScrapeResultResponse,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/v2")


def _to_response_item(item: ScrapeResponseItem) -> ScrapeResponseItemResponse:
    return ScrapeResponseItemResponse(
        url=item.url,
        markdown=item.markdown,
        extraction=item.extraction,
        error=item.error,
        stats=ScrapeItemStatsResponse(
            duration_sec=item.stats.duration_sec,
            proxy_used=item.stats.proxy_used,
            cdp_used=item.stats.cdp_used,
            captcha_solved=item.stats.captcha_solved,
        )
        if item.stats
        else None,
    )


def _to_result_response(result: ScrapeResult) -> ScrapeResultResponse:
    return ScrapeResultResponse(
        search=[_to_response_item(i) for i in result.search] if result.search else None,
        scrapes=[_to_response_item(i) for i in result.scrapes],
    )


@router.post("/scrape", response_model=ScrapeResponse)
async def scrape(request: ScrapeRequest) -> ScrapeResponse:
    execution_id = create_execution(
        graph_type=GraphType.SCRAPE,
        urls=request.urls,
        prompt=request.prompt,
        schema_json=request.schema_,
        models=request.models,
        use_proxy=request.use_proxy,
        use_cache=request.use_cache,
        search=request.search,
        search_limit=request.search_limit,
    )

    start_graph.apply_async(
        kwargs={"execution_id": execution_id},
        queue="admin",
        priority=0,
    )

    if request.is_async:
        return ScrapeResponse(execution_id=execution_id)

    broker_result = await wait_for_result(execution_id)

    return ScrapeResponse(
        execution_id=execution_id,
        data=_to_result_response(broker_result.result) if broker_result.result else None,
    )


@router.get("/scrape/{execution_id}", response_model=ExecutionStatusResponse)
async def get_scrape_status(execution_id: str) -> ExecutionStatusResponse:
    broker_result = get_result_from_broker(execution_id)
    if broker_result:
        return ExecutionStatusResponse(
            execution_id=execution_id,
            status=broker_result.status,
            progress=broker_result.progress,
            result=_to_result_response(broker_result.result) if broker_result.result else None,
            elapsed_secs=broker_result.elapsed_secs,
        )

    execution = get_execution(execution_id)
    if not execution:
        raise HTTPException(status_code=404, detail="Execution not found")

    return ExecutionStatusResponse(
        execution_id=str(execution.id),
        status=execution.status,
        progress=execution.progress,
        result=_to_result_response(execution.result) if execution.result else None,
        error=execution.error,
        elapsed_secs=float(execution.elapsed_secs) if execution.elapsed_secs is not None else None,
    )
