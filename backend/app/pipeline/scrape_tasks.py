"""Celery task for scraping web pages."""

from __future__ import annotations

import logging

from celery import shared_task
from pydantic import BaseModel

from app.metrics import observe_scrape
from app.pipeline.scraper.scrapers import ScraperConfig, parse_domain, scrape_md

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
    self: object, url: str, use_proxy: bool = False, use_headless: bool = True,
) -> dict[str, str | float | bool | int]:
    logger.info(f"Scraping {url} (proxy={use_proxy}, headless={use_headless})")

    config = ScraperConfig(url=url, use_proxy=use_proxy, use_headless=use_headless)
    result = scrape_md(config=config)

    domain = parse_domain(url)
    observe_scrape(domain, result.stats.duration_sec, success=True)

    return {
        "url": result.url,
        "markdown": result.markdown,
        "duration_sec": result.stats.duration_sec,
        "proxy_used": result.stats.proxy_used,
        "attempts": result.stats.attempts,
    }
