"""Graph: Scrape user-provided URLs and optionally extract structured data.

Pipeline with batched extraction:

1. DispatchScrape — enqueue scrape tasks for all URLs.
2. DrainScrapeAndDispatchExtract — drain completed scrapes; once all done,
   compute token-bounded batches and dispatch batch extraction tasks.
3. WaitExtract — wait for all batch extraction tasks to complete.
"""

from __future__ import annotations

import logging
import time
from typing import Any, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field
from pydantic_graph import BaseNode, End, Graph, GraphRunContext
from sqlalchemy import func, select

from app.db import close_sync_session, get_sync_session
from app.db.models import Execution, ExecutionStatus
from app.pipeline.agents.extractor import compute_extraction_batches
from app.pipeline.llm import ModelEnum
from app.pipeline.scrape_tasks import ScrapePageResult
from app.pipeline.tasks import BatchExtractionResult
from app.pipeline.tools import enqueue_batch_extraction, enqueue_scrape, get_task_result, is_task_ready
from app.pipeline.usage import UsageStats

logger = logging.getLogger(__name__)

DRAIN_TIMEOUT_SEC: int = 3600  # 1h
TOTAL_PHASES: int = 3

_RT = TypeVar("_RT", bound=BaseModel)


class BatchStatus(BaseModel):
    model_config = ConfigDict(frozen=True)

    status: Literal["failed", "success"]
    task_id: str
    error_message: str | None = None

    def __eq__(self, other: object) -> bool:
        if isinstance(other, BatchStatus):
            return self.task_id == other.task_id
        if isinstance(other, str):
            return self.task_id == other
        return NotImplemented

    def __hash__(self) -> int:
        return hash(self.task_id)


class PhaseProgress(BaseModel):
    batch_task_ids: set[str] = Field(default_factory=set)
    done: set[BatchStatus] = Field(default_factory=set)
    started_at: float = 0.0
    elapsed_mins: float | None = None

    @property
    def progress_pct(self) -> int:
        if not self.batch_task_ids:
            return 0
        return int(len(self.done) / len(self.batch_task_ids) * 100)


class ScrapeState(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    execution_id: str
    urls: list[str]
    prompt: str | None = None
    schema_json_: dict[str, Any] | None = Field(None, alias="schema_json")
    models: list[ModelEnum] | None = None
    use_proxy: bool = False

    scrapes: PhaseProgress = Field(default_factory=PhaseProgress)
    extracts: PhaseProgress = Field(default_factory=PhaseProgress)

    scraped_content: dict[str, str] = Field(default_factory=dict)
    extraction_results: dict[str, Any] = Field(default_factory=dict)

    usage: UsageStats = Field(default_factory=UsageStats)

    current_node_progress: int = 0
    progress: int = 0

    def update_progress(self, phase_index: int) -> None:
        self.progress = int((phase_index + self.current_node_progress / 100) / TOTAL_PHASES * 100)


class ScrapeOutput(BaseModel):
    results: dict[str, Any]
    errors: dict[str, str]
    usage: dict[str, Any]
    pages_scraped: int
    extractions_completed: int


def _get_task_priority(execution_id: str) -> int:
    session = get_sync_session()
    try:
        count = (
            session.execute(
                select(func.count(Execution.id)).where(
                    Execution.status.in_([ExecutionStatus.PENDING, ExecutionStatus.RUNNING])
                )
            ).scalar()
            or 1
        )
        return max(1, min(100, 100 // count))
    except Exception:
        return 50
    finally:
        close_sync_session()


def drain_tasks(
    *,
    step: PhaseProgress,
    result_type: type[_RT],
    log_prefix: str,
    timeout_sec: int,
) -> list[_RT]:
    timed_out = step.started_at > 0 and (time.time() - step.started_at) > timeout_sec
    results: list[_RT] = []

    for task_id in step.batch_task_ids:
        if task_id in step.done:
            continue
        if is_task_ready(task_id):
            try:
                result = get_task_result(task_id, result_type)
                step.done.add(BatchStatus(status="success", task_id=task_id))
                results.append(result)
            except Exception as e:
                logger.error(f"{log_prefix}.task_failed", extra={"task_id": task_id, "error": str(e)})
                step.done.add(BatchStatus(status="failed", task_id=task_id, error_message=str(e)))
        elif timed_out:
            logger.warning(f"{log_prefix}.timeout", extra={"task_id": task_id})
            step.done.add(BatchStatus(status="failed", task_id=task_id, error_message="Drain timeout"))

    return results


class DispatchScrape(BaseNode[ScrapeState, None, ScrapeOutput]):
    """Enqueue scrape tasks for all URLs."""

    async def run(self, ctx: GraphRunContext[ScrapeState]) -> DrainScrapeAndDispatchExtract | End[ScrapeOutput]:
        state = ctx.state

        if state.scrapes.batch_task_ids:
            logger.info("graph.dispatch_scrape.already_dispatched", extra={"count": len(state.scrapes.batch_task_ids)})
            return DrainScrapeAndDispatchExtract()

        priority = _get_task_priority(state.execution_id)

        for url in state.urls:
            task_id = enqueue_scrape(url, use_proxy=state.use_proxy, priority=priority)
            state.scrapes.batch_task_ids.add(task_id)

        state.scrapes.started_at = time.time()
        state.current_node_progress = 100
        state.update_progress(0)
        logger.info("graph.dispatch_scrape.dispatched", extra={"count": len(state.scrapes.batch_task_ids)})

        if not state.urls:
            return End(
                ScrapeOutput(
                    results={},
                    errors={},
                    usage=state.usage.model_dump(),
                    pages_scraped=0,
                    extractions_completed=0,
                )
            )

        return DrainScrapeAndDispatchExtract()


class DrainScrapeAndDispatchExtract(BaseNode[ScrapeState, None, ScrapeOutput]):
    """Drain completed scrapes; once all done, dispatch batched extraction tasks.

    Each tick:
    1. Drain completed scrape tasks into typed ScrapePageResult.
    2. Once all scrapes complete, compute token-bounded batches from scraped content.
    3. Dispatch one extraction task per batch (multiple URLs per LLM call).
    """

    async def run(
        self, ctx: GraphRunContext[ScrapeState]
    ) -> DrainScrapeAndDispatchExtract | WaitExtract | End[ScrapeOutput]:
        state = ctx.state

        # 1. Drain completed scrapes
        scrape_results = drain_tasks(
            step=state.scrapes,
            result_type=ScrapePageResult,
            log_prefix="graph.drain_scrapes",
            timeout_sec=DRAIN_TIMEOUT_SEC,
        )

        for result in scrape_results:
            state.scraped_content[result.url] = result.markdown

        scrapes_done = len(state.scrapes.done) == len(state.scrapes.batch_task_ids)

        state.current_node_progress = state.scrapes.progress_pct
        state.update_progress(1)

        if not scrapes_done:
            return DrainScrapeAndDispatchExtract()

        state.scrapes.elapsed_mins = round((time.time() - state.scrapes.started_at) / 60, 2)

        # 2. All scrapes done — dispatch batched extraction (if prompt provided)
        if not state.prompt or not state.scraped_content:
            return End(_build_output(state))

        priority = _get_task_priority(state.execution_id)
        batches = compute_extraction_batches(state.scraped_content, models=state.models)

        for batch in batches:
            task_id = enqueue_batch_extraction(
                batch=batch,
                prompt=state.prompt,
                schema=state.schema_json_,
                models=state.models,
                priority=priority,
            )
            state.extracts.batch_task_ids.add(task_id)

        state.extracts.started_at = time.time()
        logger.info(
            "graph.dispatch_extract.batched",
            extra={"batches": len(batches), "total_urls": len(state.scraped_content)},
        )

        return WaitExtract()


class WaitExtract(BaseNode[ScrapeState, None, ScrapeOutput]):
    async def run(self, ctx: GraphRunContext[ScrapeState]) -> WaitExtract | End[ScrapeOutput]:
        state = ctx.state

        batch_results = drain_tasks(
            step=state.extracts,
            result_type=BatchExtractionResult,
            log_prefix="graph.wait_extracts",
            timeout_sec=DRAIN_TIMEOUT_SEC,
        )

        for batch in batch_results:
            for item in batch.results:
                state.extraction_results[item.url] = item.result
            state.usage.add(batch.usage)

        state.current_node_progress = state.extracts.progress_pct
        state.update_progress(2)

        extracts_done = len(state.extracts.done) == len(state.extracts.batch_task_ids)
        if extracts_done:
            state.extracts.elapsed_mins = round((time.time() - state.extracts.started_at) / 60, 2)
            state.current_node_progress = 100
            state.update_progress(2)
            return End(_build_output(state))

        return WaitExtract()


def _collect_errors(phase: PhaseProgress) -> dict[str, str]:
    return {bs.task_id: bs.error_message for bs in phase.done if bs.status == "failed" and bs.error_message}


def _build_output(state: ScrapeState) -> ScrapeOutput:
    """Build final output from accumulated state."""
    scrape_errors = _collect_errors(state.scrapes)
    extract_errors = _collect_errors(state.extracts)

    results: dict[str, Any] = {}
    for url in state.urls:
        results[url] = {
            "content": state.scraped_content.get(url),
            "extracted": state.extraction_results.get(url),
        }

    return ScrapeOutput(
        results=results,
        errors={**scrape_errors, **extract_errors},
        usage=state.usage.model_dump(),
        pages_scraped=len(state.scraped_content),
        extractions_completed=len(state.extraction_results),
    )


scrape_graph: Graph[ScrapeState, None, ScrapeOutput] = Graph(
    nodes=[DispatchScrape, DrainScrapeAndDispatchExtract, WaitExtract],
)
