"""Web scraper using Camoufox browser with automatic retry and proxy escalation."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from time import monotonic
from urllib.parse import urlparse

import hrequests
from hrequests import BrowserSession
from markdownify import markdownify as md

from app.pipeline.scraper.browsers.get_session import close_cached_session, get_session
from app.pipeline.scraper.exceptions import BotDetectedException
from app.pipeline.scraper.helpers import (
    ScrapeStats,
    accept_all_cookies,
    check_bot_is_detected,
    check_captcha,
    check_press_and_hold,
)
from app.pipeline.scraper.solvers import (
    solve_captcha,
    solve_cloudflare_challenge,
    solve_datadome_challenge,
    solve_press_and_hold,
)

logger = logging.getLogger(__name__)


@dataclass
class ScrapeResult:
    url: str
    markdown: str | None
    stats: ScrapeStats
    error: str | None = None


@dataclass
class ScrapeResultBrowser:
    url: str
    markdown: str
    stats: ScrapeStats


def parse_domain(url: str) -> str:
    return urlparse(url).netloc.replace("www.", "")


def html_to_markdown(html: str) -> str:
    return str(md(html, heading_style="ATX"))


def scrape_md(
    *,
    config: ScraperConfig,
    retry_attempt: int = 0,
    on_heartbeat: Callable[[], None] | None = lambda: None,
    start_time: float | None = None,
) -> ScrapeResultBrowser:
    """Scrape a page to markdown with automatic retry and proxy escalation."""
    page: BrowserSession | None = None
    try:
        if on_heartbeat:
            on_heartbeat()

        logger.info("scrape.start", extra={"url": config.url, "retry_attempt": retry_attempt})
        start_time = start_time or monotonic()

        page = get_session(use_proxy=config.use_proxy, use_headless=config.use_headless)

        page.goto(config.url, wait_until="networkidle")
        url: str = page.evaluate("window.location.href;")

        if on_heartbeat:
            on_heartbeat()

        domain = parse_domain(url)

        # Handle cookie consent
        accept_all_cookies(page, domain=domain)

        if on_heartbeat:
            on_heartbeat()

        # Handle bot protection
        solve_cloudflare_challenge(page, domain=domain)
        solve_datadome_challenge(page, domain=domain)
        solve_press_and_hold(page, domain=domain)

        html = page.content
        markdown = html_to_markdown(html)

        duration = round(monotonic() - start_time, 2)
        stats = ScrapeStats(
            duration_sec=duration,
            proxy_used=config.use_proxy,
            attempts=retry_attempt,
        )

        if len(markdown) < 100:
            raise BotDetectedException(config.url, "No markdown found", stats)

        if bot_detected := check_bot_is_detected(page):
            raise BotDetectedException(config.url, f"Bot detected on page: {bot_detected}", stats)

        if check_press_and_hold(page):
            raise BotDetectedException(config.url, "Press and hold detected on page", stats)

        if check_captcha(page):
            solved = solve_captcha(page, url)
            if not solved:
                raise BotDetectedException(config.url, "Captcha detected but unsolved", stats)
            html = page.content
            markdown = html_to_markdown(html)

        logger.info("scrape.success", extra={"url": url, "duration_sec": duration})

        return ScrapeResultBrowser(
            url=url,
            markdown=markdown,
            stats=ScrapeStats(
                duration_sec=duration,
                proxy_used=config.use_proxy,
                attempts=retry_attempt,
            ),
        )

    except Exception as e:
        close_cached_session()

        if on_heartbeat:
            on_heartbeat()

        if retry_attempt >= config.max_retry:
            logger.exception(
                "scrape.error",
                extra={"url": config.url, "retry_attempt": retry_attempt, "error": str(e)},
            )
            raise

        is_bot_detected = isinstance(e, BotDetectedException)
        use_proxy = is_bot_detected
        # If headless failed, fall back to virtual display (harder to detect)
        use_headless = False if config.use_headless else config.use_headless

        new_config = config.copy_with(use_proxy=use_proxy, use_headless=use_headless)
        logger.warning(
            "scrape.retry",
            extra={
                "url": config.url,
                "retry_attempt": retry_attempt + 1,
                "error": str(e),
                "use_proxy": use_proxy,
                "use_headless": use_headless,
            },
        )
        return scrape_md(
            config=new_config,
            retry_attempt=retry_attempt + 1,
            on_heartbeat=on_heartbeat,
            start_time=start_time,
        )


def fast_scrape_md(urls: list[str], *, use_proxy: bool = False) -> list[ScrapeResult]:
    """
    Scrape multiple URLs using the TLS HTTP client (no browser, no JS).

    Much faster than browser-based scraping but won't work on JS-rendered pages.
    """

    session = hrequests.firefox.Session(timeout=30)
    results: list[ScrapeResult] = []

    for url in urls:
        start = monotonic()
        try:
            resp = session.get(url)
            if resp.status_code >= 400:
                logger.warning("fast_scrape.http_error", extra={"url": url, "status": resp.status_code})
                results.append(
                    ScrapeResult(
                        url=url,
                        markdown=None,
                        stats=ScrapeStats(duration_sec=round(monotonic() - start, 2), proxy_used=use_proxy, attempts=0),
                        error=f"HTTP {resp.status_code}",
                    )
                )
                continue

            markdown = html_to_markdown(resp.text)
            duration = round(monotonic() - start, 2)
            logger.info("fast_scrape.success", extra={"url": url, "duration_sec": duration})
            results.append(
                ScrapeResult(
                    url=url,
                    markdown=markdown,
                    stats=ScrapeStats(duration_sec=duration, proxy_used=use_proxy, attempts=0),
                )
            )
        except Exception as e:
            duration = round(monotonic() - start, 2)
            logger.warning("fast_scrape.error", extra={"url": url, "error": str(e)})
            results.append(
                ScrapeResult(
                    url=url,
                    markdown=None,
                    stats=ScrapeStats(duration_sec=duration, proxy_used=use_proxy, attempts=0),
                    error=str(e),
                )
            )

    return results


@dataclass
class ScraperConfig:
    url: str
    max_retry: int = 5
    use_proxy: bool = False
    use_headless: bool = False
    timeout: int = 30

    def copy_with(
        self,
        *,
        url: str | None = None,
        max_retry: int | None = None,
        use_proxy: bool | None = None,
        use_headless: bool | None = None,
        timeout: int | None = None,
    ) -> ScraperConfig:
        return ScraperConfig(
            url=url if url is not None else self.url,
            max_retry=max_retry if max_retry is not None else self.max_retry,
            use_proxy=use_proxy if use_proxy is not None else self.use_proxy,
            use_headless=use_headless if use_headless is not None else self.use_headless,
            timeout=timeout if timeout is not None else self.timeout,
        )
