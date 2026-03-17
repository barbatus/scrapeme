"""FastAPI API endpoints for scraping and execution tracking."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, HTTPException

from app.pipeline.orchestrator import create_execution
from app.pipeline.tasks import start_graph
from app.services.execution_service import get_execution, get_result_from_broker, wait_for_result

from .schemas import (
    ExecutionStatusResponse,
    ScrapeBulkRequest,
    ScrapeBulkResponse,
    ScrapeRequest,
    ScrapeResponse,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/v2")


@router.post("/scrape", response_model=ScrapeResponse)
async def scrape(request: ScrapeRequest) -> ScrapeResponse:
    execution_id = create_execution(
        graph_type="scrape",
        urls=[request.url],
        prompt=request.prompt,
        schema_json=request.schema_,
        models=request.models,
        use_proxy=request.use_proxy,
    )

    start_graph.apply_async(
        kwargs={"execution_id": execution_id},
        queue="admin",
        priority=0,
    )

    result: dict[str, Any] = await wait_for_result(execution_id)

    return ScrapeResponse(success=True, data=result)


@router.post("/scrape-bulk", response_model=ScrapeBulkResponse)
async def scrape_bulk(request: ScrapeBulkRequest) -> ScrapeBulkResponse:
    execution_id = create_execution(
        graph_type="scrape_bulk",
        urls=request.urls,
        prompt=request.prompt,
        schema_json=request.schema_,
        models=request.models,
        use_proxy=request.use_proxy,
    )

    start_graph.apply_async(
        kwargs={"execution_id": execution_id},
        queue="admin",
        priority=0,
    )

    return ScrapeBulkResponse(
        execution_id=execution_id,
        status="pending",
        message=f"Scrape job queued for {len(request.urls)} URLs",
    )


@router.get("/scrape/{execution_id}", response_model=ExecutionStatusResponse)
async def get_scrape_status(execution_id: str) -> ExecutionStatusResponse:
    result_data = get_result_from_broker(execution_id)
    if result_data:
        return ExecutionStatusResponse(
            execution_id=execution_id,
            status="completed",
            result=result_data,
        )

    execution = get_execution(execution_id)
    if not execution:
        raise HTTPException(status_code=404, detail="Execution not found")

    return ExecutionStatusResponse(
        execution_id=str(execution.id),
        status=execution.status.value,
        current_node=execution.current_node,
        current_node_progress=execution.current_node_progress or 0,
        result=execution.result,
        error=execution.error,
        elapsed_secs=float(execution.elapsed_secs) if execution.elapsed_secs else None,
    )
