"""Celery task for scraping web pages."""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import asdict
from time import monotonic
from typing import Any, cast

from celery import shared_task
from pydantic import BaseModel

from app.db.models.execution import ChallengeResultItem
from app.metrics import observe_scrape, observe_scrape_batch, observe_scrape_queue_wait
from app.pipeline.scraper.browsers.get_session import get_camoufox, get_cdp_pool
from app.pipeline.scraper.exceptions import BotDetectedException, BrowserClosedError
from app.pipeline.scraper.helpers import ScrapeStats
from app.pipeline.scraper.scrapers import (
    ScraperConfig,
    ScrapeResultBrowser,
    SolverSettings,
    parse_domain,
    scrape_md,
)
from app.services.domain_state import DomainState, domain_state_service
from app.services.scrape_cache import set_cached_scrape
from app.settings import settings

logger = logging.getLogger(__name__)


class BrowserScrapeResult(BaseModel):
    url: str
    original_url: str | None = None
    markdown: str = ""
    html: str = ""
    duration_sec: float = 0.0
    batch_duration_sec: float = 0.0
    proxy_used: bool = False
    headless_used: bool = True
    cdp_used: bool = False
    cached: bool = False
    attempts: int = 0
    traffic_bytes: int = 0
    challenges: list[ChallengeResultItem] = []
    error: str | None = None


class BatchScrapeResult(BaseModel):
    results: list[BrowserScrapeResult]


@shared_task(
    name="app.pipeline.scrape_tasks.scrape_pages",
    bind=True,
    autoretry_for=(BrowserClosedError,),
    retry_backoff=True,
    retry_kwargs={"max_retries": 2},
)
def scrape_pages(
    self: Any,
    urls: list[str],
    use_proxy: bool = False,
    use_headless: bool = False,
    block_images: bool = True,
    block_styles: bool = False,
    block_media: bool = True,
    skip_cdp: bool = False,
    timeout: int | None = None,
    extra_headers: dict[str, str] | None = None,
    enqueued_at: float | None = None,
    strip_content: bool = True,
) -> dict[str, list[dict[str, Any]]]:
    # Record queue wait time: from enqueue timestamp to worker pickup
    if enqueued_at is not None:
        wait = max(0.0, time.time() - enqueued_at)
        observe_scrape_queue_wait(wait, num_urls=len(urls))

    domains = [parse_domain(url) for url in urls]
    domain_states = domain_state_service.load(*domains)

    browser = get_camoufox(
        use_headless=use_headless,
        block_images=block_images,
        proxy_username=settings.proxy_username,
        proxy_pwd=settings.proxy_pwd,
    )

    def _clear_session(domain: str) -> None:
        """Clear the sticky session for a domain after a failed scrape so the next attempt rotates."""
        ds = domain_states.get(domain)
        domain_state_service.save(
            domain,
            DomainState(
                proxy_used=ds.proxy_used if ds else False,
                headless_used=ds.headless_used if ds else True,
                cdp_used=ds.cdp_used if ds else False,
                browser_state=ds.browser_state if ds else None,
                proxy_session_id=None,
            ),
        )

    def make_config(url: str) -> ScraperConfig:
        ds = domain_states.get(parse_domain(url))
        resolved_proxy = True if use_proxy else (ds.proxy_used if ds else False)
        cached_cookies: list[Any] = []
        if ds and ds.browser_state:
            cached_cookies = list(ds.browser_state.get("cookies") or [])
        cfg = ScraperConfig(
            url=url,
            use_proxy=resolved_proxy,
            use_headless=ds.headless_used if ds else use_headless,
            use_cdp=False,
            skip_cdp=skip_cdp,
            block_images=block_images,
            block_styles=block_styles,
            block_media=block_media,
            cookies=cached_cookies,
            browser_state=ds.browser_state if ds else None,
            extra_headers=extra_headers,
            proxy_session_id=ds.proxy_session_id if ds else None,
            solver_settings=SolverSettings(
                capsolver_api_key=settings.capsolver_api_key,
                captcha_token=settings.captcha_token,
                proxy_username=settings.proxy_username,
                proxy_pwd=settings.proxy_pwd,
            ),
        )
        if timeout is not None:
            cfg = cfg.copy_with(timeout=timeout)
        return cfg

    def save_and_build_result(
        url: str,
        result: ScrapeResultBrowser,
        prior_config: ScraperConfig | None = None,
        prior_stats: ScrapeStats | None = None,
        batch_duration: float = 0.0,
        prior_batch_duration: float = 0.0,
    ) -> dict[str, Any]:
        prior_duration = prior_stats.duration_sec if prior_stats else 0.0
        total_duration = prior_duration + result.stats.duration_sec
        total_batch_duration = prior_batch_duration + batch_duration
        domain = parse_domain(url)
        observe_scrape(domain, total_duration, success=True)
        domain_state_service.save(
            domain,
            DomainState(
                proxy_used=result.stats.proxy_used,
                headless_used=result.stats.headless_used,
                cdp_used=result.stats.cdp_used,
                browser_state=result.browser_state,
                proxy_session_id=result.stats.proxy_session_id,
            ),
        )
        browser_result = BrowserScrapeResult(
            url=result.url,
            original_url=url if result.url != url else None,
            markdown=result.markdown,
            html=result.html,
            duration_sec=total_duration,
            batch_duration_sec=total_batch_duration,
            proxy_used=result.stats.proxy_used,
            headless_used=result.stats.headless_used,
            cdp_used=result.stats.cdp_used,
            attempts=result.stats.attempts,
            traffic_bytes=result.stats.traffic_bytes,
            challenges=[ChallengeResultItem.model_validate(asdict(c)) for c in result.stats.challenges],
        )
        if result.markdown:
            set_cached_scrape(url, browser_result.model_dump_json())
        if strip_content:
            return browser_result.model_dump(exclude={"markdown", "html"})
        return browser_result.model_dump()

    # Phase 1: scrape all URLs in parallel via browser pool
    batch_start = monotonic()

    async def scrape_with_timeout(url: str) -> ScrapeResultBrowser:
        cfg = make_config(url)
        return await asyncio.wait_for(
            scrape_md(config=cfg, browser=browser, start_time=monotonic()),
            timeout=cfg.timeout + 60,  # navigation timeout + 60s for bot detection/solving
        )

    async def phase1() -> list[object]:
        return list(
            await asyncio.gather(
                *[scrape_with_timeout(url) for url in urls],
                return_exceptions=True,
            )
        )

    camoufox_gathered = cast(
        list[ScrapeResultBrowser | BaseException],
        browser.execute(phase1()),
    )

    for r in camoufox_gathered:
        if isinstance(r, BrowserClosedError):
            logger.warning("scrape_pages.browser_closed", extra={"url_count": len(urls)})
            raise r

    batch_duration = round(monotonic() - batch_start, 2)
    batch_had_error = any(
        isinstance(r, BaseException) or (isinstance(r, ScrapeResultBrowser) and not r.markdown)
        for r in camoufox_gathered
    )
    observe_scrape_batch(batch_duration, success=not batch_had_error)

    # Build results, collect CDP retry candidates
    results: list[dict[str, Any]] = [{}] * len(urls)
    cdp_retries: list[tuple[int, BotDetectedException]] = []

    for i, (url, r) in enumerate(zip(urls, camoufox_gathered, strict=False)):
        if isinstance(r, BotDetectedException) and not skip_cdp:
            cdp_retries.append((i, r))
            _clear_session(parse_domain(url))
        elif isinstance(r, BaseException):
            stats = getattr(r, "stats", None)
            results[i] = BrowserScrapeResult(
                url=url,
                error=str(r),
                batch_duration_sec=batch_duration,
                duration_sec=stats.duration_sec if stats else 0.0,
                proxy_used=stats.proxy_used if stats else False,
                headless_used=stats.headless_used if stats else True,
                cdp_used=stats.cdp_used if stats else False,
                attempts=stats.attempts if stats else 0,
                traffic_bytes=stats.traffic_bytes if stats else 0,
            ).model_dump()
            _clear_session(parse_domain(url))
        else:
            results[i] = save_and_build_result(url, r, batch_duration=batch_duration)

    # Phase 2: retry bot-detected URLs on CDP
    cdp_pool = get_cdp_pool(cdp_url=settings.cdp_url) if cdp_retries and not skip_cdp else None
    if cdp_retries and cdp_pool is None:
        for idx, exc in cdp_retries:
            results[idx] = BrowserScrapeResult(
                url=exc.config.url,
                error=str(exc),
                cdp_used=True,
                batch_duration_sec=batch_duration,
            ).model_dump()
    elif cdp_pool:
        logger.info("scrape_pages.cdp_escalation", extra={"count": len(cdp_retries)})

        cdp_batch_start = monotonic()

        async def phase2() -> list[object]:
            return list(
                await asyncio.gather(
                    *[
                        scrape_md(
                            config=exc.config.copy_with(use_proxy=True, use_cdp=True),
                            browser=cdp_pool,
                            start_time=monotonic(),
                        )
                        for _, exc in cdp_retries
                    ],
                    return_exceptions=True,
                )
            )

        cdp_gathered = cast(list[ScrapeResultBrowser | BaseException], cdp_pool.execute(phase2()))
        cdp_batch_duration = round(monotonic() - cdp_batch_start, 2)

        for (idx, exc), r in zip(cdp_retries, cdp_gathered, strict=True):
            if isinstance(r, BaseException):
                results[idx] = BrowserScrapeResult(
                    url=exc.config.url,
                    error=str(r),
                    cdp_used=True,
                    batch_duration_sec=round(batch_duration + cdp_batch_duration, 2),
                ).model_dump()
            else:
                results[idx] = save_and_build_result(
                    exc.config.url,
                    r,
                    prior_config=exc.config,
                    prior_stats=exc.stats,
                    batch_duration=cdp_batch_duration,
                    prior_batch_duration=batch_duration,
                )

    return {"results": results}
