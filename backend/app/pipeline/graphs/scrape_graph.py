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
from app.db.models import (
    ChallengeStatus,
    Execution,
    ExecutionStatus,
    ScrapeItemStats,
    ScrapeResponseItem,
    ScrapeResult,
    SearchStats,
)
from app.pipeline.agents.extractor import compute_extraction_batches
from app.pipeline.llm import ModelEnum
from app.pipeline.scrape_tasks import BatchScrapeResult, BrowserScrapeResult
from app.pipeline.search import parse_search_html
from app.pipeline.tasks import BatchExtractionResult
from app.pipeline.tools import (
    enqueue_batch_extraction,
    enqueue_scrape,
    enqueue_scrape_batch,
    get_task_result,
    is_task_ready,
)
from app.pipeline.usage import AIUsageStats

logger = logging.getLogger(__name__)

DRAIN_TIMEOUT_SEC: int = 3600  # 1h
TOTAL_PHASES: int = 3

_RT = TypeVar("_RT", bound=BaseModel)


class BatchStatus(BaseModel):
    model_config = ConfigDict(frozen=True)

    status: Literal["failed", "success"]
    task_id: str
    urls: tuple[str, ...] = ()
    error_message: str | None = None

    def __eq__(self, other: object) -> bool:
        if isinstance(other, BatchStatus):
            return self.task_id == other.task_id
        if isinstance(other, str):
            return self.task_id == other
        return NotImplemented

    def __hash__(self) -> int:
        return hash(self.task_id)


class ExtractionResult(BaseModel):
    data: Any = None
    duration_sec: float | None = None
    error: str | None = None


class PhaseProgress(BaseModel):
    batch_task_ids: set[str] = Field(default_factory=set)
    task_urls: dict[str, list[str]] = Field(default_factory=dict)
    cached_task_ids: set[str] = Field(default_factory=set)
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
    use_cache: bool = False
    search: str | None = None
    search_limit: int = 3

    # Search phase tracking
    search_task_id: str | None = None
    search_engine: Literal["google", "bing"] = "google"
    search_attempts: list[SearchStats] = Field(default_factory=list)
    # URLs discovered by search
    found_urls: list[str] = Field(default_factory=list)

    scrapes: PhaseProgress = Field(default_factory=PhaseProgress)
    extracts: PhaseProgress = Field(default_factory=PhaseProgress)

    # url → browser scrape result (includes error for failed scrapes)
    scrape_results_by_url: dict[str, BrowserScrapeResult] = Field(default_factory=dict)
    # url → extraction result + duration
    extraction_results_by_url: dict[str, ExtractionResult] = Field(default_factory=dict)

    @property
    def scraped_content(self) -> dict[str, str]:
        """url → markdown."""
        return {url: r.markdown for url, r in self.scrape_results_by_url.items() if r.markdown}

    ai_usage: AIUsageStats = Field(default_factory=AIUsageStats)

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
        urls = tuple(step.task_urls.get(task_id, []))
        if is_task_ready(task_id):
            try:
                result = get_task_result(task_id, result_type)
                step.done.add(BatchStatus(status="success", task_id=task_id, urls=urls))
                results.append((task_id, result))
            except Exception as e:
                logger.error(f"{log_prefix}.task_failed", extra={"task_id": task_id, "error": str(e)})
                step.done.add(BatchStatus(status="failed", task_id=task_id, urls=urls, error_message=str(e)))
        elif timed_out:
            logger.warning(f"{log_prefix}.timeout", extra={"task_id": task_id})
            step.done.add(BatchStatus(status="failed", task_id=task_id, urls=urls, error_message="Drain timeout"))

    return results


GOOGLE_SEARCH_URL = "https://www.google.com/search?q={query}&hl=en"
BING_SEARCH_URL = "https://www.bing.com/search?form=&q={query}"


class RouteNode(BaseNode[ScrapeState, None, ScrapeOutput]):
    """Route to SearchNode or DispatchScrape based on request params."""

    async def run(self, ctx: GraphRunContext[ScrapeState]) -> SearchNode | DispatchScrape:
        if ctx.state.search:
            return SearchNode()
        return DispatchScrape()


def _dispatch_search_scrape(
    *,
    execution_id: str,
    search_engine: Literal["google", "bing"],
    search: str,
) -> str:
    url_template = GOOGLE_SEARCH_URL if search_engine == "google" else BING_SEARCH_URL
    search_url = url_template.format(query=quote_plus(search))

    priority = _get_task_priority(execution_id)
    task_id = enqueue_scrape(
        search_url,
        use_proxy=True,
        use_headless=False,
        use_cache=False,
        max_retry=3,
        min_markdown_length=200,
        priority=priority,
    )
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
            batch = get_task_result(task_id, BatchScrapeResult)
            result = batch.results[0]
            captcha_solved = any(c.status == ChallengeStatus.SOLVED for c in result.challenges)
            state.search_attempts.append(
                SearchStats(
                    engine=state.search_engine,
                    url=result.url,
                    duration_sec=result.duration_sec,
                    proxy_used=result.proxy_used,
                    cdp_used=result.cdp_used,
                    captcha_solved=captcha_solved,
                )
            )
            html = result.html
        except Exception as e:
            logger.warning("graph.search.scrape_failed", extra={"engine": state.search_engine, "error": str(e)})
            if state.search_engine == "google":
                logger.info("graph.search.fallback_to_bing")
                state.search_engine = "bing"
                state.search_task_id = None
                return SearchNode()
            logger.error("graph.search.both_failed", extra={"query": state.search})
            return End(ScrapeOutput(scrapes=[]))

        search_results = parse_search_html(html, engine=state.search_engine)
        urls = [r.url for r in search_results[: state.search_limit]]
        if not urls:
            logger.warning("graph.search.no_results", extra={"query": state.search})
            return End(ScrapeOutput(scrapes=[]))

        state.scrape_results_by_url[result.url] = result
        state.urls.extend(urls)
        state.found_urls = urls
        logger.info("graph.search.resolved", extra={"count": len(urls), "urls": urls})
        return DispatchScrape()


SCRAPE_BATCH_SIZE: int = 4


class DispatchScrape(BaseNode[ScrapeState, None, ScrapeOutput]):
    """Enqueue scrape tasks for batches of URLs (up to SCRAPE_BATCH_SIZE per task)."""

    async def run(self, ctx: GraphRunContext[ScrapeState]) -> DrainScrapeAndDispatchExtract | End[ScrapeOutput]:
        state = ctx.state

        if state.scrapes.batch_task_ids:
            logger.info("graph.dispatch_scrape.already_dispatched", extra={"count": len(state.scrapes.batch_task_ids)})
            return DrainScrapeAndDispatchExtract()

        if not state.urls:
            return End(ScrapeOutput(scrapes=[]))

        priority = _get_task_priority(state.execution_id)

        # Batch URLs into groups of SCRAPE_BATCH_SIZE
        for i in range(0, len(state.urls), SCRAPE_BATCH_SIZE):
            batch_urls = state.urls[i : i + SCRAPE_BATCH_SIZE]
            task_id = enqueue_scrape_batch(
                batch_urls,
                use_proxy=state.use_proxy,
                priority=priority,
            )
            state.scrapes.batch_task_ids.add(task_id)
            state.scrapes.task_urls[task_id] = batch_urls

        state.scrapes.started_at = time.time()
        state.current_node_progress = 100
        state.update_progress(0)
        logger.info(
            "graph.dispatch_scrape.dispatched",
            extra={"batches": len(state.scrapes.batch_task_ids), "urls": len(state.urls)},
        )

        return DrainScrapeAndDispatchExtract()


class DrainScrapeAndDispatchExtract(BaseNode[ScrapeState, None, ScrapeOutput]):
    """Drain completed scrapes; once all done, dispatch batched extraction tasks.

    Each tick:
    1. Drain completed scrape tasks into typed BrowserScrapeResult.
    2. Once all scrapes complete, compute token-bounded batches from scraped content.
    3. Dispatch one extraction task per batch (multiple URLs per LLM call).
    """

    async def run(
        self, ctx: GraphRunContext[ScrapeState]
    ) -> DrainScrapeAndDispatchExtract | WaitExtract | End[ScrapeOutput]:
        state = ctx.state

        # 1. Drain completed scrape batches
        scrape_batches = drain_tasks(
            step=state.scrapes,
            result_type=BatchScrapeResult,
            log_prefix="graph.drain_scrapes",
            timeout_sec=DRAIN_TIMEOUT_SEC,
        )

        batch_by_task = {task_id: batch for task_id, batch in scrape_batches}

        for batch_status in state.scrapes.done:
            batch = batch_by_task.get(batch_status.task_id)
            if batch:
                for result in batch.results:
                    state.scrape_results_by_url[result.url] = result
                    if result.original_url:
                        state.scrape_results_by_url[result.original_url] = result
            elif batch_status.status == "failed" and batch_status.error_message:
                for url in batch_status.urls:
                    state.scrape_results_by_url[url] = BrowserScrapeResult(
                        url=url,
                        error=batch_status.error_message,
                    )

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

        for extraction_batch in batches:
            task_id = enqueue_batch_extraction(
                batch=extraction_batch,
                prompt=state.prompt,
                schema=state.schema_json_,
                models=state.models,
                priority=priority,
            )
            state.extracts.batch_task_ids.add(task_id)
            state.extracts.task_urls[task_id] = extraction_batch.urls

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

        batch_by_task = {task_id: batch for task_id, batch in batch_results}

        for batch_status in state.extracts.done:
            batch = batch_by_task.get(batch_status.task_id)
            if batch:
                batch_secs = round(batch.elapsed_secs, 2) if batch.elapsed_secs else None
                for i, input_url in enumerate(batch_status.urls):
                    result_data = batch.results[i].result if i < len(batch.results) else None
                    state.extraction_results_by_url[input_url] = ExtractionResult(
                        data=result_data,
                        duration_sec=batch_secs,
                    )
                state.ai_usage.add(batch.usage)
            elif batch_status.status == "failed" and batch_status.error_message:
                for url in batch_status.urls:
                    state.extraction_results_by_url[url] = ExtractionResult(
                        error=batch_status.error_message,
                    )

        state.current_node_progress = state.extracts.progress_pct
        state.update_progress(2)

        extracts_done = len(state.extracts.done) == len(state.extracts.batch_task_ids)
        if extracts_done:
            state.extracts.elapsed_mins = round((time.time() - state.extracts.started_at) / 60, 2)
            state.current_node_progress = 100
            state.update_progress(2)
            return End(_build_output(state))

        return WaitExtract()


def _build_scrape_item(url: str, state: ScrapeState) -> ScrapeResponseItem:
    scrape_data = state.scrape_results_by_url.get(url)
    extraction = state.extraction_results_by_url.get(url)
    stats = (
        ScrapeItemStats(
            cached=scrape_data.cached,
            extraction_duration_sec=extraction.duration_sec if extraction else None,
        )
        if scrape_data and scrape_data.cached
        else ScrapeItemStats(
            scrape_duration_sec=scrape_data.duration_sec,
            extraction_duration_sec=extraction.duration_sec if extraction else None,
            proxy_used=scrape_data.proxy_used,
            headless_used=scrape_data.headless_used,
            cdp_used=scrape_data.cdp_used,
            attempts=scrape_data.attempts,
            challenges=scrape_data.challenges,
        )
        if scrape_data
        else None
    )
    return ScrapeResponseItem(
        url=url,
        markdown=state.scraped_content.get(url),
        extraction=extraction.data if extraction else None,
        error=(scrape_data.error if scrape_data else None) or (extraction.error if extraction else None),
        stats=stats,
    )


def _build_output(state: ScrapeState) -> ScrapeOutput:
    """Build final output from accumulated state."""
    found_url_set = set(state.found_urls)

    # Search results — URLs discovered by search engine
    search_results = [_build_scrape_item(u, state) for u in state.found_urls] or None

    # Scrapes — directly passed URLs
    scrapes = [_build_scrape_item(u, state) for u in state.urls if u not in found_url_set]

    return ScrapeOutput(
        search=search_results,
        scrapes=scrapes,
        search_stats=state.search_attempts,
        ai_usage=state.ai_usage if state.ai_usage.by_model else None,
    )


scrape_graph: Graph[ScrapeState, None, ScrapeOutput] = Graph(
    nodes=[RouteNode, SearchNode, DispatchScrape, DrainScrapeAndDispatchExtract, WaitExtract],
)
