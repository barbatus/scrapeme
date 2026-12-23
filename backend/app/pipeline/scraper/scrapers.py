"""Web scraper using Camoufox browser with automatic retry, proxy escalation, and CDP fallback."""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import logging
import re
import secrets
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from time import monotonic
from typing import TYPE_CHECKING, Any
from urllib.parse import urlparse

import hrequests
from markdownify import markdownify as md
from playwright.async_api import Download
from playwright.async_api import Error as PlaywrightError

from .browsers.camoufox_browser import CamoufoxBrowser, build_sticky_proxy
from .browsers.get_session import BrowserSession

if TYPE_CHECKING:
    from playwright._impl._api_structures import SetCookieParam
    from playwright.async_api import StorageState
from .browsers.page_session import BrowserPageSession
from .consent_cookies import CONSENT_COOKIES
from .exceptions import BotDetectedException, ProxyUnavailableError, RateLimitException, ScraperException
from .helpers import ScrapeStats
from .solvers import (
    ChallengeResult,
    accept_all_cookies,
    detect_bot,
    solve_challenges,
)
from .solvers.detectors import CHECK_BOT_RE, MIN_CONTENT_LENGTH
from .solvers.settings import configure as configure_solvers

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
    url: str  # post-redirect URL
    original_url: str
    markdown: str
    html: str
    stats: ScrapeStats
    browser_state: StorageState | None = None


BOT_RETRY_DELAY_SEC: float = 5


def parse_domain(url: str) -> str:
    return urlparse(url).netloc.replace("www.", "")


def html_to_markdown(html: str) -> str:
    text = str(md(html, heading_style="ATX"))
    text = _TRAILING_SPACES.sub("", text)
    text = _EXCESSIVE_BLANK_LINES.sub("\n\n", text)
    return text.strip()


def _gen_session_id() -> str:
    """Generate a 10-char uppercase hex session ID for sticky proxy sessions."""
    return secrets.token_hex(5).upper()


def _bot_detected_exception(
    config: ScraperConfig,
    blocked: object,
    start_time: float,
    retry_attempt: int,
) -> BotDetectedException:
    duration = round(monotonic() - start_time, 2)
    return BotDetectedException(
        config.url,
        f"Bot detected: {blocked}",
        ScrapeStats(
            duration_sec=duration,
            proxy_used=config.use_proxy,
            attempts=retry_attempt,
            proxy_session_id=config.proxy_session_id,
        ),
        config=config,
    )


async def _detect_and_solve_bot(
    page: BrowserPageSession,
    *,
    url: str,
    domain: str,
    config: ScraperConfig,
    proxy_uri: str | None = None,
    start_time: float,
    retry_attempt: int,
    attempt: int = 0,
) -> list[ChallengeResult]:
    """Detect bot protection and attempt to solve. Recurses once on failure."""
    blocked: object = f"HTTP 401 on {url}" if page.status_code == 401 else await detect_bot(page)
    if not blocked:
        return []

    if attempt >= 1:
        raise _bot_detected_exception(config, blocked, start_time, retry_attempt)

    # Wait for challenge elements to render
    await asyncio.sleep(2)
    challenges = await solve_challenges(page, url=url, domain=domain, proxy_uri=proxy_uri)

    return challenges + await _detect_and_solve_bot(
        page,
        url=url,
        domain=domain,
        config=config,
        proxy_uri=proxy_uri,
        start_time=start_time,
        retry_attempt=retry_attempt,
        attempt=attempt + 1,
    )


async def _extract_page_content(
    page: BrowserPageSession,
    *,
    max_attempts: int = 3,
) -> tuple[str, str, str]:
    """Extract URL, domain, and HTML from page. Retries on mid-navigation errors."""
    last_err: Exception = RuntimeError("No attempts made")
    for attempt in range(max_attempts):
        try:
            url = str(await page.evaluate("window.location.href;"))
            domain = parse_domain(url)
            html = await page.get_content()
            return url, domain, html
        except Exception as e:
            last_err = e
            if "navigating" not in str(e) or attempt >= max_attempts - 1:
                raise
            await asyncio.sleep(0.5)
    raise last_err


def _apply_solver_settings(settings: SolverSettings) -> None:
    configure_solvers(
        capsolver_api_key=settings.capsolver_api_key,
        captcha_token=settings.captcha_token,
        proxy_username=settings.proxy_username,
        proxy_pwd=settings.proxy_pwd,
    )


class DownloadCapture:
    """Captures a file the navigation turned into a download."""

    def __init__(self, page: BrowserPageSession) -> None:
        self._done = asyncio.Event()
        self._content: str | None = None
        page.page.on("download", self._on_download)

    async def _on_download(self, download: Download) -> None:
        try:
            path = await download.path()
            if path:
                self._content = Path(path).read_text(encoding="utf-8", errors="replace")
        finally:
            self._done.set()

    async def wait(self, timeout: float) -> str | None:
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(self._done.wait(), timeout)
        return self._content


async def _finish(
    page: BrowserPageSession,
    browser: BrowserSession,
    config: ScraperConfig,
    *,
    url: str,
    html: str,
    challenges: list[ChallengeResult],
    start_time: float,
    retry_attempt: int,
    on_validate: Callable[[str], None] | None,
) -> ScrapeResultBrowser:
    """Validate the fetched content, capture session state, release the page and build the result."""
    convert = config.markdown_fn or html_to_markdown
    markdown = convert(html)

    if len(markdown) < config.min_markdown_length:
        raise _bot_detected_exception(
            config,
            f"short markdown ({len(markdown)} chars)",
            start_time,
            retry_attempt,
        )
    # Soft blocks render the site shell around an error message, which only the converted content exposes.
    if wall := CHECK_BOT_RE.search(markdown[:MIN_CONTENT_LENGTH]):
        raise _bot_detected_exception(config, f"bot wall in content: {wall.group(0)!r}", start_time, retry_attempt)

    duration = round(monotonic() - start_time, 2)

    if on_validate:
        on_validate(markdown)

    try:
        browser_state = await page.context.storage_state()
    except Exception:
        browser_state = None
    await page.flush_traffic()
    traffic_bytes = page.traffic_bytes
    await browser.async_release_page(page)

    logger.info("scrape.success", extra={"url": url, "duration_sec": duration})

    return ScrapeResultBrowser(
        url=url,
        original_url=config.url,
        markdown=markdown,
        html=html,
        stats=ScrapeStats(
            duration_sec=duration,
            proxy_used=config.use_proxy,
            attempts=retry_attempt,
            headless_used=config.use_headless,
            cdp_used=config.use_cdp,
            traffic_bytes=traffic_bytes,
            proxy_session_id=config.proxy_session_id,
            challenges=challenges,
        ),
        browser_state=browser_state,
    )


async def scrape_md(
    *,
    config: ScraperConfig,
    browser: BrowserSession,
    retry_attempt: int = 0,
    on_validate: Callable[[str], None] | None = None,
    start_time: float | None = None,
    last_exception: Exception | None = None,
) -> ScrapeResultBrowser:
    start_time = start_time or monotonic()

    if config.cooldown_sec > 0:
        await asyncio.sleep(config.cooldown_sec)

    if config.solver_settings:
        _apply_solver_settings(config.solver_settings)

    if retry_attempt == 0:
        browser.record_scrape()

    if config.use_proxy and not browser.has_proxy:
        config = dataclasses.replace(config, use_proxy=False, use_mobile=False, proxy_session_id=None)

    # Auto-generate sticky session ID for proxy attempts that don't have one
    if config.use_proxy and not config.proxy_session_id:
        config = dataclasses.replace(config, proxy_session_id=_gen_session_id())

    page: BrowserPageSession | None = None
    try:
        logger.info(
            "scrape.start",
            extra={
                "url": config.url,
                "retry_attempt": retry_attempt,
                "use_proxy": config.use_proxy,
                "use_mobile": config.use_mobile,
                "proxy_session_id": config.proxy_session_id,
                "solve_challenges": config.solve_challenges,
            },
        )

        page = await browser.async_new_page(
            use_proxy=config.use_proxy,
            use_mobile=config.use_mobile,
            proxy_session_id=config.proxy_session_id,
            accept_downloads=True,
        )
        if config.extra_headers:
            await page.page.set_extra_http_headers(config.extra_headers)
        block_styles = config.block_styles and not config.solve_challenges
        block_scripts = config.block_scripts and not config.solve_challenges
        if config.block_images or block_styles or config.block_media or block_scripts or config.extra_blocked_hosts:
            await page.install_resource_blocking(
                block_images=config.block_images,
                block_styles=block_styles,
                block_media=config.block_media,
                block_scripts=block_scripts,
                extra_blocked_hosts=config.extra_blocked_hosts,
            )
        try:
            cookies_to_inject = config.cookies if config.cookies is not None else CONSENT_COOKIES
            await page.inject_cookies(cookies_to_inject)
        except Exception:
            logger.debug("scrape.consent_cookies_skipped", extra={"url": config.url})

        download = DownloadCapture(page)
        try:
            await page.goto(config.url, wait_until="domcontentloaded", timeout=config.timeout * 1000)
        except PlaywrightError as e:
            # A response served as a download (e.g. an RSS feed) makes goto raise while the file still lands.
            downloaded = await download.wait(timeout=10)
            if downloaded is None:
                # Firefox reports a proxy refusing the connection only as "<unknown error>".
                if (
                    config.use_proxy
                    and "<unknown error>" in str(e)
                    and isinstance(browser, CamoufoxBrowser)
                    and (reason := await browser.recheck_proxy())
                ):
                    raise ProxyUnavailableError(config.url, reason) from e
                raise
            return await _finish(
                page,
                browser,
                config,
                url=config.url,
                html=downloaded,
                challenges=[],
                start_time=start_time,
                retry_attempt=retry_attempt,
                on_validate=on_validate,
            )
        # 401/403 are how bot walls serve their challenge page
        if page.status_code is not None and page.status_code >= 400 and page.status_code not in (401, 403):
            if page.status_code == 429:
                raise RateLimitException(config.url, page.status_code)
            raise ScraperException(f"HTTP {page.status_code} on {config.url}")
        await asyncio.sleep(config.wait_dom_sec)

        await accept_all_cookies(page)

        url = str(await page.evaluate("window.location.href;"))
        domain = parse_domain(url)

        # Bot detection: only invoke solvers when explicitly enabled (final retry).
        # First attempts skip solvers and just rotate IPs.
        if config.solve_challenges:
            proxy_uri: str | None = None
            if (
                isinstance(browser, CamoufoxBrowser)
                and config.proxy_session_id
                and (browser.mobile_proxy or browser.proxy)
            ):
                active_proxy = (
                    browser.mobile_proxy if (config.use_mobile and browser.mobile_proxy) else browser.proxy
                ) or browser.mobile_proxy
                sticky = build_sticky_proxy(active_proxy, config.proxy_session_id)
                host = sticky["server"].split("://", 1)[-1]  # strip scheme → host:port
                proxy_uri = f"{sticky['username']}:{sticky['password']}@{host}"
            challenges = await _detect_and_solve_bot(
                page,
                url=url,
                domain=domain,
                config=config,
                proxy_uri=proxy_uri,
                start_time=start_time,
                retry_attempt=retry_attempt,
            )
        else:
            blocked = await detect_bot(page)
            if blocked:
                raise _bot_detected_exception(config, blocked, start_time, retry_attempt)
            challenges = []

        url, domain, html = await _extract_page_content(page)
        return await _finish(
            page,
            browser,
            config,
            url=url,
            html=html,
            challenges=challenges,
            start_time=start_time,
            retry_attempt=retry_attempt,
            on_validate=on_validate,
        )

    except Exception as e:
        if page:
            await browser.async_release_page(page)

        # Rate limit (429): retry same config after cooldown, up to 2 times.
        if isinstance(e, RateLimitException):
            if config.rate_limit_retries < 2:
                logger.warning(
                    "scrape.retry_rate_limit",
                    extra={"url": config.url, "attempt": config.rate_limit_retries + 1},
                )
                new_config = dataclasses.replace(
                    config,
                    rate_limit_retries=config.rate_limit_retries + 1,
                    cooldown_sec=BOT_RETRY_DELAY_SEC,
                )
                return await scrape_md(
                    config=new_config,
                    browser=browser,
                    retry_attempt=retry_attempt,
                    on_validate=on_validate,
                    start_time=start_time,
                    last_exception=e,
                )
            raise

        is_bot_detected = isinstance(e, BotDetectedException)
        if not is_bot_detected:
            # Non-bot error (timeout, navigation, etc.): retry once with the same config.
            if isinstance(e, ProxyUnavailableError) or (
                last_exception is not None and not isinstance(last_exception, BotDetectedException)
            ):
                raise
            logger.warning(
                "scrape.retry_non_bot",
                extra={"url": config.url, "error": str(e)},
            )
            return await scrape_md(
                config=config,
                browser=browser,
                retry_attempt=retry_attempt + 1,
                on_validate=on_validate,
                start_time=start_time,
                last_exception=e,
            )
        if not browser.has_proxy:
            raise

        # State machine: no_proxy → proxy → fail
        if not config.use_proxy:
            # Escalate to first proxy attempt with a fresh sticky session.
            new_config = dataclasses.replace(
                config,
                use_proxy=True,
                proxy_session_id=_gen_session_id(),
                proxy_attempts=1,
            )
        elif config.proxy_attempts < 2:
            enable_solve = config.proxy_attempts >= 1
            new_config = dataclasses.replace(
                config,
                proxy_session_id=_gen_session_id(),
                proxy_attempts=config.proxy_attempts + 1,
                solve_challenges=enable_solve,
            )
        else:
            # Exhausted proxy attempts — give up.
            logger.exception(
                "scrape.error",
                extra={
                    "url": config.url,
                    "use_proxy": config.use_proxy,
                    "proxy_session": config.proxy_session_id,
                    "proxy_attempts": config.proxy_attempts,
                    "solve_challenges": config.solve_challenges,
                    "retry_attempt": retry_attempt,
                    "error": str(e),
                },
            )
            raise

        logger.warning(
            "scrape.retry",
            extra={
                "url": config.url,
                "error": str(e),
                "retry_attempt": retry_attempt + 1,
                "from_proxy": config.use_proxy,
                "from_session": config.proxy_session_id,
                "next_proxy": new_config.use_proxy,
                "next_session": new_config.proxy_session_id,
                "next_solve": new_config.solve_challenges,
            },
        )

        return await scrape_md(
            config=new_config,
            browser=browser,
            retry_attempt=retry_attempt + 1,
            on_validate=on_validate,
            start_time=start_time,
            last_exception=e,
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
                logger.warning(
                    "fast_scrape.http_error",
                    extra={"url": url, "status": resp.status_code},
                )
                results.append(
                    ScrapeResult(
                        url=url,
                        markdown=None,
                        stats=ScrapeStats(
                            duration_sec=round(monotonic() - start, 2),
                            proxy_used=use_proxy,
                            attempts=0,
                        ),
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
class SolverSettings:
    """API keys and proxy credentials for captcha solvers."""

    capsolver_api_key: str
    captcha_token: str
    proxy_username: str | None = None
    proxy_pwd: str | None = None


@dataclass
class ScraperConfig:
    url: str
    use_proxy: bool = False
    use_headless: bool = False
    use_cdp: bool = False
    skip_cdp: bool = False
    timeout: int = 60
    wait_dom_sec: int = 1
    block_images: bool = True
    block_styles: bool = True
    block_media: bool = True
    block_scripts: bool = False
    extra_blocked_hosts: list[str] = field(default_factory=list)
    min_markdown_length: int = 100
    browser_state: dict[str, object] | None = None
    cookies: list[SetCookieParam] | None = None
    extra_headers: dict[str, str] | None = None
    proxy_session_id: str | None = None
    cooldown_sec: float = 0
    rate_limit_retries: int = 0
    proxy_attempts: int = 0
    solve_challenges: bool = False
    solver_settings: SolverSettings | None = None
    markdown_fn: Callable[[str], str] | None = None
    use_mobile: bool = False

    def copy_with(
        self,
        *,
        url: str | None = None,
        use_proxy: bool | None = None,
        use_headless: bool | None = None,
        use_cdp: bool | None = None,
        skip_cdp: bool | None = None,
        timeout: int | None = None,
        block_images: bool | None = None,
        block_styles: bool | None = None,
        block_media: bool | None = None,
    ) -> ScraperConfig:
        overrides: dict[str, Any] = {
            k: v
            for k, v in {
                "url": url,
                "use_proxy": use_proxy,
                "use_headless": use_headless,
                "use_cdp": use_cdp,
                "skip_cdp": skip_cdp,
                "timeout": timeout,
                "block_images": block_images,
                "block_styles": block_styles,
                "block_media": block_media,
            }.items()
            if v is not None
        }
        effective_use_cdp = use_cdp if use_cdp is not None else self.use_cdp
        overrides["wait_dom_sec"] = 8 if effective_use_cdp else self.wait_dom_sec
        return dataclasses.replace(self, **overrides)
