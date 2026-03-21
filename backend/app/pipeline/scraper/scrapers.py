"""Web scraper using Camoufox browser with automatic retry, proxy escalation, and CDP fallback."""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from time import monotonic
from urllib.parse import urlparse

import hrequests
from hrequests import BrowserSession
from markdownify import markdownify as md

from app.pipeline.scraper.browsers.cdp_session import CDPSession
from app.pipeline.scraper.browsers.get_session import close_cached_session, get_session
from app.pipeline.scraper.exceptions import BotDetectedException
from app.pipeline.scraper.helpers import ScrapeStats
from app.pipeline.scraper.solvers import (
    accept_all_cookies,
    detect_bot,
    solve_challenges,
)

logger = logging.getLogger(__name__)

_TRAILING_SPACES = re.compile(r"[ \t]+$", re.MULTILINE)
_EXCESSIVE_BLANK_LINES = re.compile(r"\n{3,}")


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
    html: str
    stats: ScrapeStats
    browser_state: dict[str, object] | None = None


def parse_domain(url: str) -> str:
    return urlparse(url).netloc.replace("www.", "")


def html_to_markdown(html: str) -> str:
    text = str(md(html, heading_style="ATX"))
    text = _TRAILING_SPACES.sub("", text)
    text = _EXCESSIVE_BLANK_LINES.sub("\n\n", text)
    return text.strip()


def _get_storage_state(
    page: BrowserSession | CDPSession,
) -> dict[str, object] | None:
    """Extract browser storage state (cookies + localStorage) from any page session."""
    try:
        ctx = getattr(page, "context", None)
        if ctx is not None and hasattr(ctx, "storage_state"):
            result = ctx.storage_state()
            if isinstance(result, dict):
                return result
    except Exception:
        pass
    return None


def scrape_md(
    *,
    config: ScraperConfig,
    retry_attempt: int = 0,
    on_heartbeat: Callable[[], None] | None = lambda: None,
    on_validate: Callable[[str], None] | None = None,
    start_time: float | None = None,
) -> ScrapeResultBrowser:
    """Scrape a page to markdown with automatic retry and proxy escalation."""
    page: BrowserSession | CDPSession | None = None
    try:
        if on_heartbeat:
            on_heartbeat()

        logger.info("scrape.start", extra={"url": config.url, "retry_attempt": retry_attempt})
        start_time = start_time or monotonic()

        page = get_session(
            use_proxy=config.use_proxy,
            use_headless=config.use_headless,
            use_cdp=config.use_cdp,
            browser_state=config.browser_state,
        )

        timeout_ms = config.timeout * 1000
        page.goto(config.url, wait_until="domcontentloaded", timeout=timeout_ms)
        time.sleep(config.wait_dom_sec)

        url: str = page.evaluate("window.location.href;")

        if on_heartbeat:
            on_heartbeat()

        domain = parse_domain(url)

        # Handle cookie consent
        accept_all_cookies(page, domain=domain)

        if on_heartbeat:
            on_heartbeat()

        # Handle bot protection
        challenges = solve_challenges(page, url=url, domain=domain)

        html = page.content
        markdown = html_to_markdown(html)

        duration = round(monotonic() - start_time, 2)
        stats = ScrapeStats(
            duration_sec=duration,
            proxy_used=config.use_proxy,
            attempts=retry_attempt,
            challenges=challenges,
        )

        blocked = detect_bot(page)
        if blocked:
            raise BotDetectedException(
                config.url,
                f"Bot detected: {blocked}",
                stats,
                escalate_to_cdp=True,
            )

        if on_validate:
            on_validate(markdown)

        browser_state: dict[str, object] | None = _get_storage_state(page)

        logger.info("scrape.success", extra={"url": url, "duration_sec": duration})

        return ScrapeResultBrowser(
            url=url,
            markdown=markdown,
            html=html,
            stats=ScrapeStats(
                duration_sec=duration,
                proxy_used=config.use_proxy,
                attempts=retry_attempt,
                headless_used=config.use_headless,
                cdp_used=config.use_cdp,
                challenges=challenges,
            ),
            browser_state=browser_state,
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

        if not is_bot_detected:
            raise

        use_proxy = True
        # If headless failed, fall back to virtual display (harder to detect)
        use_headless = False if config.use_headless else config.use_headless
        # Escalate to CDP immediately if captcha failed, or after max retry
        force_cdp = e.escalate_to_cdp if isinstance(e, BotDetectedException) else False
        use_cdp = not config.skip_cdp and (
            config.use_cdp or force_cdp or (retry_attempt >= config.max_retry and config.use_proxy)
        )

        new_config = config.copy_with(use_proxy=use_proxy, use_headless=use_headless, use_cdp=use_cdp)
        logger.warning(
            "scrape.retry",
            extra={
                "url": config.url,
                "retry_attempt": retry_attempt + 1,
                "error": str(e),
                "use_proxy": use_proxy,
                "use_headless": use_headless,
                "use_cdp": use_cdp,
            },
        )
        return scrape_md(
            config=new_config,
            retry_attempt=retry_attempt + 1,
            on_heartbeat=on_heartbeat,
            on_validate=on_validate,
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
    use_cdp: bool = False
    skip_cdp: bool = False
    timeout: int = 10
    wait_dom_sec: int = 5
    browser_state: dict[str, object] | None = None  # Playwright storage_state

    def copy_with(
        self,
        *,
        url: str | None = None,
        max_retry: int | None = None,
        use_proxy: bool | None = None,
        use_headless: bool | None = None,
        use_cdp: bool | None = None,
        skip_cdp: bool | None = None,
        timeout: int | None = None,
    ) -> ScraperConfig:
        return ScraperConfig(
            url=url if url is not None else self.url,
            max_retry=max_retry if max_retry is not None else self.max_retry,
            use_proxy=use_proxy if use_proxy is not None else self.use_proxy,
            use_headless=use_headless if use_headless is not None else self.use_headless,
            use_cdp=use_cdp if use_cdp is not None else self.use_cdp,
            skip_cdp=skip_cdp if skip_cdp is not None else self.skip_cdp,
            timeout=timeout if timeout is not None else self.timeout,
            wait_dom_sec=8 if (use_cdp if use_cdp is not None else self.use_cdp) else self.wait_dom_sec,
            browser_state=self.browser_state,
        )
