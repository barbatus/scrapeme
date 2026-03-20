"""Celery task for scraping web pages."""

from __future__ import annotations

import logging

from celery import shared_task
from pydantic import BaseModel

from app.metrics import observe_scrape
from app.pipeline.scraper.scrapers import ScraperConfig, parse_domain, scrape_md
from app.services.domain_state import DomainState, domain_state_service

logger = logging.getLogger(__name__)


class ScrapePageResult(BaseModel):
    url: str
    markdown: str
    duration_sec: float
    proxy_used: bool
    attempts: int


@shared_task(
    name="app.pipeline.scrape_tasks.scrape_page",
    bind=True,
    max_retries=2,
    default_retry_delay=10,
    autoretry_for=(Exception,),
    retry_backoff=True,
    retry_backoff_max=60,
)
def scrape_page(
    self: object,
    url: str,
    use_proxy: bool = False,
    use_headless: bool = True,
) -> dict[str, str | float | bool | int]:
    domain = parse_domain(url)

    # Load previous domain state to skip trial-and-error escalation
    domain_state = domain_state_service.load(domain)
    if domain_state:
        use_proxy = use_proxy or domain_state.proxy_used
        use_headless = domain_state.headless_used
        use_cdp = domain_state.cdp_used and not domain_state.browser_state
        browser_state = domain_state.browser_state
        logger.info(
            f"Scraping {url} (from domain state: proxy={use_proxy}, headless={use_headless}, cdp={use_cdp})",
        )
    else:
        use_cdp = False
        browser_state = None
        logger.info(f"Scraping {url} (proxy={use_proxy}, headless={use_headless})")

    config = ScraperConfig(
        url=url,
        use_proxy=use_proxy,
        use_headless=use_headless,
        use_cdp=use_cdp,
        browser_state=browser_state,
    )
    result = scrape_md(config=config)

    observe_scrape(domain, result.stats.duration_sec, success=True)

    # Save domain state for future scrapes
    new_state = DomainState(
        proxy_used=result.stats.proxy_used,
        headless_used=result.stats.headless_used,
        cdp_used=result.stats.cdp_used,
        browser_state=result.browser_state,
    )
    domain_state_service.save(domain, new_state)

    return {
        "url": result.url,
        "markdown": result.markdown,
        "duration_sec": result.stats.duration_sec,
        "proxy_used": result.stats.proxy_used,
        "attempts": result.stats.attempts,
    }
