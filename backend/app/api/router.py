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
    AIUsageResponse,
    ExecutionStatusResponse,
    ScrapeItemStatsResponse,
    ScrapeRequest,
    ScrapeResponse,
    ScrapeResponseItemResponse,
    ScrapeResultResponse,
    SearchStatsResponse,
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
            scrape_duration_sec=item.stats.scrape_duration_sec,
            extraction_duration_sec=item.stats.extraction_duration_sec,
            proxy_used=item.stats.proxy_used,
            cdp_used=item.stats.cdp_used,
            cached=item.stats.cached,
            captcha_solved=item.stats.captcha_solved,
        )
        if item.stats
        else None,
    )


def _to_result_response(result: ScrapeResult) -> ScrapeResultResponse:
    ai_usage = (
        AIUsageResponse(
            input_tokens=result.ai_usage.input_tokens,
            output_tokens=result.ai_usage.output_tokens,
            total_tokens=result.ai_usage.total_tokens,
        )
        if result.ai_usage and result.ai_usage.by_model
        else None
    )
    search_stats = None
    if result.search_stats:
        last = result.search_stats[-1]
        total_duration = round(sum(s.duration_sec or 0 for s in result.search_stats), 2)
        search_stats = SearchStatsResponse(
            engine_used=last.engine,
            duration_sec=total_duration,
        )
    return ScrapeResultResponse(
        search=[_to_response_item(i) for i in result.search] if result.search else None,
        scrapes=[_to_response_item(i) for i in result.scrapes],
        search_stats=search_stats,
        ai_usage=ai_usage,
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
        elapsed_sec=broker_result.elapsed_secs,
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
            elapsed_sec=broker_result.elapsed_secs,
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
        elapsed_sec=float(execution.elapsed_secs) if execution.elapsed_secs is not None else None,
    )
