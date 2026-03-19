"""Graph: Scrape user-provided URLs and optionally extract structured data.

Pipeline with batched extraction:

0. SearchNode (optional) — scrape Google/Bing, parse results, populate URLs.
1. DispatchScrape — enqueue scrape tasks for all URLs.
2. DrainScrapeAndDispatchExtract — drain completed scrapes; once all done,
   compute token-bounded batches and dispatch batch extraction tasks.
3. WaitExtract — wait for all batch extraction tasks to complete.
"""

from __future__ import annotations

import logging
import time
from typing import Any, Literal, TypeVar
from urllib.parse import quote_plus

from pydantic import BaseModel, ConfigDict, Field
from pydantic_graph import BaseNode, End, Graph, GraphRunContext
from sqlalchemy import func, select

from app.db import close_sync_session, get_sync_session
from app.db.models import Execution, ExecutionStatus, ScrapeResponseItem, ScrapeResult
from app.pipeline.agents.extractor import compute_extraction_batches
from app.pipeline.agents.search import parse_search_results
from app.pipeline.llm import ModelEnum
from app.pipeline.scrape_tasks import ScrapePageResult
from app.pipeline.tasks import BatchExtractionResult
from app.pipeline.tools import enqueue_batch_extraction, enqueue_scrape, get_task_result, is_task_ready, scrape_task_id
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
    models: list[ModelEnum]
    use_proxy: bool = False
    use_cache: bool = True
    search: str | None = None
    search_limit: int = 3

    # Search phase tracking
    search_task_id: str | None = None
    search_engine: Literal["google", "bing"] = "google"

    scrapes: PhaseProgress = Field(default_factory=PhaseProgress)
    extracts: PhaseProgress = Field(default_factory=PhaseProgress)

    # task_id → url (reverse lookup)
    task_url_map: dict[str, str] = Field(default_factory=dict)
    # task_id → result
    scrape_results_by_task: dict[str, str] = Field(default_factory=dict)
    extraction_results_by_task: dict[str, Any] = Field(default_factory=dict)

    @property
    def scraped_content(self) -> dict[str, str]:
        """url → markdown, derived from task-keyed results."""
        return {
            self.task_url_map[tid]: md for tid, md in self.scrape_results_by_task.items() if tid in self.task_url_map
        }

    @property
    def extraction_results(self) -> dict[str, Any]:
        """url → extracted, derived from task-keyed results."""
        merged: dict[str, Any] = {}
        for batch in self.extraction_results_by_task.values():
            merged.update(batch)
        return merged

    usage: UsageStats = Field(default_factory=UsageStats)

    current_node_progress: int = 0
    progress: int = 0

    def update_progress(self, phase_index: int) -> None:
        self.progress = int((phase_index + self.current_node_progress / 100) / TOTAL_PHASES * 100)


ScrapeOutput = ScrapeResult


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
) -> list[tuple[str, _RT]]:
    """Drain completed tasks, returning (task_id, result) tuples."""
    timed_out = step.started_at > 0 and (time.time() - step.started_at) > timeout_sec
    results: list[tuple[str, _RT]] = []

    for task_id in step.batch_task_ids:
        if task_id in step.done:
            continue
        if is_task_ready(task_id):
            try:
                result = get_task_result(task_id, result_type)
                step.done.add(BatchStatus(status="success", task_id=task_id))
                results.append((task_id, result))
            except Exception as e:
                logger.error(f"{log_prefix}.task_failed", extra={"task_id": task_id, "error": str(e)})
                step.done.add(BatchStatus(status="failed", task_id=task_id, error_message=str(e)))
        elif timed_out:
            logger.warning(f"{log_prefix}.timeout", extra={"task_id": task_id})
            step.done.add(BatchStatus(status="failed", task_id=task_id, error_message="Drain timeout"))

    return results


GOOGLE_SEARCH_URL = "https://www.google.com/search?q={query}&hl=en"
BING_SEARCH_URL = "https://www.bing.com/search?q={query}&setlang=en"


class RouteNode(BaseNode[ScrapeState, None, ScrapeOutput]):
    """Route to SearchNode or DispatchScrape based on request params."""

    async def run(self, ctx: GraphRunContext[ScrapeState]) -> SearchNode | DispatchScrape:
        if ctx.state.search:
            return SearchNode()
        return DispatchScrape()


def _dispatch_search_scrape(*, execution_id: str, search_engine: Literal["google", "bing"], search: str) -> str:
    url_template = GOOGLE_SEARCH_URL if search_engine == "google" else BING_SEARCH_URL
    search_url = url_template.format(query=quote_plus(search))

    priority = _get_task_priority(execution_id)
    task_id = enqueue_scrape(search_url, use_proxy=True, use_cache=False, priority=priority)
    logger.info("graph.search.dispatched", extra={"engine": search_engine, "query": search})
    return task_id


class SearchNode(BaseNode[ScrapeState, None, ScrapeOutput]):
    """Scrape a search engine, parse results with LLM, and populate state.urls.

    Phase 1: enqueue search scrape.
    Phase 2: drain result, parse with LLM, set URLs.
    Falls back to Bing if Google scrape fails or returns empty results.
    """

    async def run(self, ctx: GraphRunContext[ScrapeState]) -> SearchNode | DispatchScrape | End[ScrapeOutput]:
        state = ctx.state

        # Phase 1: dispatch search scrape
        if state.search_task_id is None and state.search:
            state.search_task_id = _dispatch_search_scrape(
                execution_id=state.execution_id,
                search_engine=state.search_engine,
                search=state.search,
            )
            return SearchNode()

        # Phase 2: drain and parse
        task_id = state.search_task_id
        assert task_id is not None
        if not is_task_ready(task_id):
            return SearchNode()

        try:
            result = get_task_result(task_id, ScrapePageResult)
            markdown = result.markdown.strip()
        except Exception as e:
            logger.warning("graph.search.scrape_failed", extra={"engine": state.search_engine, "error": str(e)})
            markdown = None

        if not markdown or len(markdown) < 200:
            if state.search_engine == "google":
                logger.info("graph.search.fallback_to_bing")
                state.search_engine = "bing"
                state.search_task_id = None
                return SearchNode()
            logger.error("graph.search.both_failed", extra={"query": state.search})
            return End(ScrapeOutput(responses=[]))

        # Parse search results with LLM
        try:
            search_results = await parse_search_results(markdown)
        except Exception as e:
            logger.error("graph.search.parse_failed", extra={"error": str(e)})
            return End(ScrapeOutput(responses=[]))

        urls = [r.url for r in search_results[: state.search_limit]]
        if not urls:
            logger.warning("graph.search.no_results", extra={"query": state.search})
            return End(ScrapeOutput(responses=[]))

        state.urls = urls
        logger.info("graph.search.resolved", extra={"count": len(urls), "urls": urls})
        return DispatchScrape()


class DispatchScrape(BaseNode[ScrapeState, None, ScrapeOutput]):
    """Enqueue scrape tasks for all URLs."""

    async def run(self, ctx: GraphRunContext[ScrapeState]) -> DrainScrapeAndDispatchExtract | End[ScrapeOutput]:
        state = ctx.state

        if state.scrapes.batch_task_ids:
            logger.info("graph.dispatch_scrape.already_dispatched", extra={"count": len(state.scrapes.batch_task_ids)})
            return DrainScrapeAndDispatchExtract()

        priority = _get_task_priority(state.execution_id)

        for url in state.urls:
            task_id = enqueue_scrape(url, use_proxy=state.use_proxy, use_cache=state.use_cache, priority=priority)
            state.scrapes.batch_task_ids.add(task_id)
            state.task_url_map[task_id] = url

        state.scrapes.started_at = time.time()
        state.current_node_progress = 100
        state.update_progress(0)
        logger.info("graph.dispatch_scrape.dispatched", extra={"count": len(state.scrapes.batch_task_ids)})

        if not state.urls:
            return End(ScrapeOutput(responses=[]))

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

        for task_id, result in scrape_results:
            state.scrape_results_by_task[task_id] = result.markdown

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

        for task_id, batch in batch_results:
            mapping: dict[str, Any] = {}
            for i, input_url in enumerate(batch.urls):
                if i < len(batch.results):
                    mapping[input_url] = batch.results[i].result
            state.extraction_results_by_task[task_id] = mapping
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


def _build_output(state: ScrapeState) -> ScrapeOutput:
    """Build final output from accumulated state."""
    error_by_task = {
        bs.task_id: bs.error_message
        for bs in (*state.scrapes.done, *state.extracts.done)
        if bs.status == "failed" and bs.error_message
    }

    responses = [
        ScrapeResponseItem(
            url=url,
            markdown=state.scraped_content.get(url),
            extracted=state.extraction_results.get(url),
            error=error_by_task.get(scrape_task_id(url)),
        )
        for url in state.urls
    ]

    return ScrapeOutput(
        responses=responses,
    )


scrape_graph: Graph[ScrapeState, None, ScrapeOutput] = Graph(
    nodes=[RouteNode, SearchNode, DispatchScrape, DrainScrapeAndDispatchExtract, WaitExtract],
)
