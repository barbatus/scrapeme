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
    broker_queue_depth,
    count_workers_for_queue,
    enqueue_batch_extraction,
    enqueue_scrape_batch,
    get_task_result,
    is_task_lost,
    is_task_ready,
)
from app.pipeline.usage import AIUsageStats
from app.services.scrape_cache import get_cached_scrape
from app.settings import settings

logger = logging.getLogger(__name__)


DRAIN_TIMEOUT_SEC: int = 3600  # 1h
# Grace periods before declaring a PENDING task as lost.
# Must exceed the respective visibility_timeout so RabbitMQ has time to redeliver.
SCRAPE_LOST_TASK_GRACE_SEC: int = settings.scrape_task_timeout_sec + 60
EXTRACT_LOST_TASK_GRACE_SEC: int = settings.agent_task_timeout_sec + 60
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
    block_images: bool = True
    block_styles: bool = False
    use_cache: bool = False
    html: bool = False
    search: str | None = None
    search_limit: int = 3

    # Search phase tracking
    search_task_id: str | None = None
    search_attempts: list[SearchStats] = Field(default_factory=list)
    search_engine_used: str | None = None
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
        out: dict[str, str] = {}
        for url, r in self.scrape_results_by_url.items():
            content = r.html if self.html else r.markdown
            if not content:
                cached_json = get_cached_scrape(url)
                if cached_json:
                    cached = BrowserScrapeResult.model_validate_json(cached_json)
                    content = cached.html if self.html else cached.markdown
            if content:
                out[url] = content
        return out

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


def _dynamic_grace_sec(
    *,
    queue_depth: int,
    workers: int,
    base_grace_sec: int,
    per_task_sec: int,
) -> int:
    """Compute a phase-grace that scales with the broker queue depth.

    base_grace covers a single in-flight task taking its worst-case time.
    The expected drain (every queued task — including tasks from concurrent
    executions sharing the queue — processed sequentially per worker) is
    added on top.
    """
    if queue_depth <= 0:
        return base_grace_sec
    estimated_drain = (queue_depth / workers) * per_task_sec
    return base_grace_sec + int(estimated_drain)


def drain_tasks(
    *,
    step: PhaseProgress,
    result_type: type[_RT],
    log_prefix: str,
    timeout_sec: int,
    lost_task_grace_sec: int,
    queue_name: str,
    per_task_sec: int,
) -> list[tuple[str, _RT]]:
    """Drain completed tasks, returning (task_id, result) tuples."""
    timed_out = step.started_at > 0 and (time.time() - step.started_at) > timeout_sec
    elapsed = time.time() - step.started_at if step.started_at > 0 else 0

    workers = count_workers_for_queue(queue_name)
    broker_depth = broker_queue_depth(queue_name) or 0
    local_pending = len(step.batch_task_ids) - len(step.done)
    queue_depth = max(broker_depth, local_pending)
    dynamic_grace = _dynamic_grace_sec(
        queue_depth=queue_depth,
        workers=workers,
        base_grace_sec=lost_task_grace_sec,
        per_task_sec=per_task_sec,
    )
    check_lost = elapsed > dynamic_grace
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
        elif check_lost and is_task_lost(task_id):
            logger.warning(f"{log_prefix}.task_lost", extra={"task_id": task_id, "elapsed_sec": elapsed})
            step.done.add(
                BatchStatus(
                    status="failed",
                    task_id=task_id,
                    urls=urls,
                    error_message="Task lost",
                )
            )

    return results


GOOGLE_SEARCH_URL = "https://www.google.com/search?q={query}"
BING_SEARCH_URL = "https://www.bing.com/search?q={query}"


class RouteNode(BaseNode[ScrapeState, None, ScrapeOutput]):
    """Route to SearchNode or DispatchScrape based on request params."""

    async def run(self, ctx: GraphRunContext[ScrapeState]) -> SearchNode | DispatchScrape:
        if ctx.state.search:
            return SearchNode()
        return DispatchScrape()


def _parse_engine_result(
    result: BrowserScrapeResult,
    engine: Literal["google", "bing"],
    state: ScrapeState,
) -> list[str]:
    captcha_solved = any(c.status == ChallengeStatus.SOLVED for c in result.challenges)
    state.search_attempts.append(
        SearchStats(
            engine=engine,
            url=result.url,
            duration_sec=result.batch_duration_sec or result.duration_sec,
            proxy_used=result.proxy_used,
            stealth_used=result.cdp_used,
            captcha_solved=captcha_solved,
            traffic_bytes=result.traffic_bytes,
        )
    )
    if result.error or not result.html:
        return []
    search_results = parse_search_html(result.html, engine=engine)
    return [r.url for r in search_results[: state.search_limit]]


class SearchNode(BaseNode[ScrapeState, None, ScrapeOutput]):
    """Scrape Google and Bing in one batch task, prefer Google, fall back to Bing.

    Phase 1: dispatch a single scrape task with search URLs.
    Phase 2: drain results, parse both, pick winner.
    """

    async def run(self, ctx: GraphRunContext[ScrapeState]) -> SearchNode | DispatchScrape | End[ScrapeOutput]:
        state = ctx.state
        query = state.search or ""

        # Phase 1: dispatch both engines in a single batch task
        if state.search_task_id is None:
            google_url = GOOGLE_SEARCH_URL.format(query=quote_plus(query))
            bing_url = BING_SEARCH_URL.format(query=quote_plus(query))
            priority = _get_task_priority(state.execution_id)
            state.search_task_id = enqueue_scrape_batch(
                [google_url, bing_url],
                use_proxy=True,
                block_images=False,
                timeout=20,
                priority=priority,
            )
            logger.info("graph.search.dispatched", extra={"query": query})
            return SearchNode()

        # Phase 2: drain and pick winner
        if not is_task_ready(state.search_task_id):
            return SearchNode()

        try:
            batch = get_task_result(state.search_task_id, BatchScrapeResult)
        except Exception as e:
            logger.error("graph.search.task_failed", extra={"error": str(e)})
            return End(ScrapeOutput(scrapes=[]))

        google_result = batch.results[0]
        bing_result = batch.results[1]

        google_urls = _parse_engine_result(google_result, "google", state)
        bing_urls = _parse_engine_result(bing_result, "bing", state)

        # Prefer Google; fall back to Bing
        if google_urls:
            urls, result = google_urls, google_result
            state.search_engine_used = "google"
        elif bing_urls:
            urls, result = bing_urls, bing_result
            state.search_engine_used = "bing"
        else:
            logger.warning("graph.search.no_results", extra={"query": query})
            return End(ScrapeOutput(scrapes=[]))

        state.scrape_results_by_url[result.url] = result
        state.urls.extend(urls)
        state.found_urls = urls
        logger.info("graph.search.resolved", extra={"count": len(urls), "urls": urls})
        return DispatchScrape()


SCRAPE_BATCH_SIZE: int = 5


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

        # Per-URL cache lookup
        urls_to_scrape: list[str] = []
        if state.use_cache:
            for url in state.urls:
                if url in state.scrape_results_by_url:
                    continue
                cached_json = get_cached_scrape(url)
                if cached_json:
                    result = BrowserScrapeResult.model_validate_json(cached_json)
                    result.cached = True
                    state.scrape_results_by_url[url] = result
                    if result.original_url:
                        state.scrape_results_by_url[result.original_url] = result
                else:
                    urls_to_scrape.append(url)
            logger.info(
                "graph.dispatch_scrape.cache_lookup",
                extra={"cached": len(state.urls) - len(urls_to_scrape), "uncached": len(urls_to_scrape)},
            )
        else:
            urls_to_scrape = list(state.urls)

        if not urls_to_scrape:
            # All URLs served from cache — nothing to enqueue
            state.scrapes.started_at = time.time()
            state.current_node_progress = 100
            state.update_progress(0)
            return DrainScrapeAndDispatchExtract()

        # Batch uncached URLs into groups of SCRAPE_BATCH_SIZE
        for i in range(0, len(urls_to_scrape), SCRAPE_BATCH_SIZE):
            batch_urls = urls_to_scrape[i : i + SCRAPE_BATCH_SIZE]
            task_id = enqueue_scrape_batch(
                batch_urls,
                use_proxy=state.use_proxy,
                block_images=state.block_images,
                block_styles=state.block_styles,
                priority=priority,
            )
            state.scrapes.batch_task_ids.add(task_id)
            state.scrapes.task_urls[task_id] = batch_urls

        state.scrapes.started_at = time.time()
        state.current_node_progress = 100
        state.update_progress(0)
        logger.info(
            "graph.dispatch_scrape.dispatched",
            extra={"batches": len(state.scrapes.batch_task_ids), "urls": len(urls_to_scrape)},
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
            lost_task_grace_sec=SCRAPE_LOST_TASK_GRACE_SEC,
            queue_name="scrape",
            per_task_sec=settings.scrape_task_timeout_sec,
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
            lost_task_grace_sec=EXTRACT_LOST_TASK_GRACE_SEC,
            queue_name="agent",
            per_task_sec=settings.agent_task_timeout_sec,
        )

        batch_by_task = {task_id: batch for task_id, batch in batch_results}

        for batch_status in state.extracts.done:
            batch = batch_by_task.get(batch_status.task_id)
            if batch:
                batch_sec = round(batch.elapsed_sec, 2) if batch.elapsed_sec else None
                for i, input_url in enumerate(batch_status.urls):
                    result_data = batch.results[i].result if i < len(batch.results) else None
                    state.extraction_results_by_url[input_url] = ExtractionResult(
                        data=result_data,
                        duration_sec=batch_sec,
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
            from_cached=scrape_data.cached,
            extraction_duration_sec=extraction.duration_sec if extraction else None,
        )
        if scrape_data and scrape_data.cached
        else ScrapeItemStats(
            scrape_duration_sec=scrape_data.duration_sec,
            batch_duration_sec=scrape_data.batch_duration_sec,
            extraction_duration_sec=extraction.duration_sec if extraction else None,
            proxy_used=scrape_data.proxy_used,
            headless_used=scrape_data.headless_used,
            stealth_used=scrape_data.cdp_used,
            attempts=scrape_data.attempts,
            traffic_bytes=scrape_data.traffic_bytes,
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

    winning = next((s for s in state.search_attempts if s.engine == state.search_engine_used), None)
    return ScrapeOutput(
        search=search_results,
        scrapes=scrapes,
        search_stats=state.search_attempts,
        search_engine_used=winning,
        ai_usage=state.ai_usage if state.ai_usage.by_model else None,
    )


scrape_graph: Graph[ScrapeState, None, ScrapeOutput] = Graph(
    nodes=[RouteNode, SearchNode, DispatchScrape, DrainScrapeAndDispatchExtract, WaitExtract],
)
