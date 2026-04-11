"""FastAPI API endpoints for scraping and execution tracking."""

from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException

import app.pipeline.worker  # noqa: F401 — must init Celery apps before
from app.db.models import GraphType, ScrapeResponseItem, ScrapeResult
from app.pipeline.cost import evaluate_cost
from app.pipeline.orchestrator import create_execution
from app.pipeline.tasks import start_graph
from app.services.execution_service import get_execution, get_result_from_broker, wait_for_result

from .schemas import (
    AIUsageResponse,
    CostResponse,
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
            scrape_duration_sec=item.stats.batch_duration_sec or item.stats.scrape_duration_sec,
            extraction_duration_sec=item.stats.extraction_duration_sec,
            proxy_used=item.stats.proxy_used,
            stealth_used=item.stats.stealth_used,
            from_cached=item.stats.from_cached,
            captcha_solved=item.stats.captcha_solved,
            traffic_bytes=item.stats.traffic_bytes,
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
    if result.search_engine_used:
        search_stats = SearchStatsResponse(
            engine_used=result.search_engine_used.engine,
            duration_sec=result.search_engine_used.duration_sec,
        )

    cost_breakdown = evaluate_cost(result)
    scrape_cost = (
        cost_breakdown.infra_cost
        + cost_breakdown.proxy_cost
        + cost_breakdown.cdp_cost
        + cost_breakdown.captcha_cost
        + cost_breakdown.search_cost
    )
    cost = CostResponse(
        scrape_cost=round(scrape_cost, 5),
        ai_cost=round(cost_breakdown.ai_cost, 5),
        total_cost=round(cost_breakdown.total_cost, 5),
    )

    return ScrapeResultResponse(
        search=[_to_response_item(i) for i in result.search] if result.search else None,
        scrapes=[_to_response_item(i) for i in result.scrapes],
        search_stats=search_stats,
        ai_usage=ai_usage,
        cost=cost,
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
        block_images=request.block_images,
        block_styles=request.block_styles,
        block_media=request.block_media,
        use_cache=request.use_cache,
        html=request.html,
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
        elapsed_sec=broker_result.elapsed_sec,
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
            elapsed_sec=broker_result.elapsed_sec,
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
