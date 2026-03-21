"""Celery task for scraping web pages."""

from __future__ import annotations

import logging
from dataclasses import asdict
from time import monotonic
from typing import Any

from celery import shared_task
from pydantic import BaseModel

from app.db.models.execution import ChallengeResultItem
from app.metrics import observe_scrape
from app.pipeline.scraper.exceptions import BotDetectedException
from app.pipeline.scraper.scrapers import ScraperConfig, parse_domain, scrape_md
from app.services.domain_state import DomainState, domain_state_service

logger = logging.getLogger(__name__)


class BrowserScrapeResult(BaseModel):
    url: str
    original_url: str | None = None
    markdown: str = ""
    html: str = ""
    duration_sec: float = 0.0
    proxy_used: bool = False
    headless_used: bool = True
    cdp_used: bool = False
    cached: bool = False
    attempts: int = 0
    challenges: list[ChallengeResultItem] = []
    error: str | None = None


@shared_task(
    name="app.pipeline.scrape_tasks.scrape_page",
    bind=True,
    max_retries=2,
)
def scrape_page(
    self: Any,
    url: str,
    use_proxy: bool = False,
    use_headless: bool = True,
    max_retry: int = 3,
    skip_cdp: bool = False,
    min_markdown_length: int = 100,
) -> dict[str, str | float | bool | int]:
    domain = parse_domain(url)
    start = monotonic()

    # Load previous domain state to skip trial-and-error escalation
    domain_state = domain_state_service.load(domain)
    if domain_state:
        use_proxy = use_proxy or domain_state.proxy_used
        use_headless = domain_state.headless_used
        use_cdp = not skip_cdp and (domain_state.cdp_used and not domain_state.browser_state)
        browser_state = domain_state.browser_state
        logger.info(
            f"Scraping {url} (from domain state: proxy={use_proxy}, headless={use_headless}, cdp={use_cdp})",
        )
    else:
        use_cdp = False
        browser_state = None
        logger.info(f"Scraping {url} (proxy={use_proxy}, headless={use_headless}, cdp={use_cdp})")

    config = ScraperConfig(
        url=url,
        max_retry=max_retry,
        use_proxy=use_proxy,
        use_headless=use_headless,
        use_cdp=use_cdp,
        skip_cdp=skip_cdp,
        browser_state=browser_state,
    )

    def _validate_markdown(markdown: str) -> None:
        if len(markdown) < min_markdown_length:
            raise BotDetectedException(url, f"Markdown too short ({len(markdown)} < {min_markdown_length})")

    try:
        result = scrape_md(config=config, on_validate=_validate_markdown)
    except Exception as e:
        try:
            self.retry(exc=e, countdown=0)
        except self.MaxRetriesExceededError:
            elapsed = round(monotonic() - start, 2)
            logger.exception("scrape_page.failed", extra={"url": url, "error": str(e), "elapsed": elapsed})
            observe_scrape(domain, elapsed, success=False)
            return BrowserScrapeResult(
                url=url,
                duration_sec=elapsed,
                proxy_used=use_proxy,
                headless_used=use_headless,
                cdp_used=use_cdp,
                error=str(e),
            ).model_dump()

    elapsed = round(monotonic() - start, 2)
    observe_scrape(domain, elapsed, success=True)

    # Save domain state for future scrapes
    new_state = DomainState(
        proxy_used=result.stats.proxy_used,
        headless_used=result.stats.headless_used,
        cdp_used=result.stats.cdp_used,
        browser_state=result.browser_state,
    )
    domain_state_service.save(domain, new_state)

    return BrowserScrapeResult(
        url=result.url,
        original_url=url if result.url != url else None,
        markdown=result.markdown,
        html=result.html,
        duration_sec=elapsed,
        proxy_used=result.stats.proxy_used,
        headless_used=result.stats.headless_used,
        cdp_used=result.stats.cdp_used,
        attempts=result.stats.attempts,
        challenges=[ChallengeResultItem.model_validate(asdict(c)) for c in result.stats.challenges],
    ).model_dump()
