"""Single Camoufox browser that supports concurrent page creation."""

from __future__ import annotations

import asyncio
import logging
import os
import platform
import signal
from collections.abc import Sequence
from contextlib import suppress
from threading import Event, Lock, Thread
from typing import TYPE_CHECKING, Any, TypedDict

import psutil
from browserforge.fingerprints import Screen
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

if TYPE_CHECKING:
    from concurrent.futures import Future

    from playwright._impl._api_structures import SetCookieParam
    from playwright.async_api import Browser, BrowserContext, StorageState

from camoufox.async_api import AsyncNewBrowser, AsyncNewContext
from hrequests.browser.engine import BrowserEngine, assert_browser
from hrequests.browser.proxy import Proxy

from ..cache import Cache
from ..exceptions import BrowserClosedError
from .page_session import BrowserPageSession
from .proxy import ProxyProvider
from .proxy import from_url as build_proxy_url

logger = logging.getLogger(__name__)

OS_MAP = {"Linux": "linux", "Darwin": "macos", "Windows": "windows"}
URL_RECYCLE_THRESHOLD = 100
_PROXY_VALIDATION_TTL_SEC = 24 * 60 * 60  # cache a successful proxy validation for 24h


def _proxy_cache_key(proxy: Proxy) -> str:
    pw = proxy.to_playwright()
    return f"proxy_valid:{pw.get('server', '')}|{pw.get('username', '')}"


def _process_tree_rss_mb(pid: int) -> float:
    """Return total RSS in MB for a process and all its descendants."""
    try:
        root = psutil.Process(pid)
    except psutil.NoSuchProcess:
        return 0.0
    total = 0
    for proc in [root, *root.children(recursive=True)]:
        try:
            total += proc.memory_info().rss
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return total / (1024 * 1024)


def sticky_proxy_password(base_password: str, session_id: str) -> str:
    return f"{base_password}_session-{session_id}_lifetime-30"


def build_sticky_proxy(proxy: Proxy, session_id: str) -> dict[str, str]:
    """Construct a per-context proxy dict with a sticky session ID (30 min lifetime)."""
    proxy_dict = dict(proxy.to_playwright())
    proxy_dict["password"] = sticky_proxy_password(proxy_dict["password"], session_id)
    return proxy_dict


class _DaemonEngine(BrowserEngine):
    def __init__(self, browser_type: str = "firefox") -> None:
        assert_browser(browser_type)
        self.browser_type = browser_type
        self.loop = asyncio.new_event_loop()
        self.start_event = Event()
        self.running_futures: set[Future[object]] = set()
        self.running_futures_lock = Lock()
        self.thread = Thread(
            target=self._BrowserEngine__thread_worker,  # type: ignore[attr-defined]
            name=f"Camoufox-{id(self)}",
            daemon=True,
        )
        self.thread.start()

    def stop(self) -> None:
        if not self.thread.is_alive():
            return
        with self.running_futures_lock:
            for f in self.running_futures:
                if not f.done():
                    f.cancel()
        with suppress(Exception):
            proc = self.playwright._connection._transport._proc  # type: ignore[attr-defined]

            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                proc.kill()
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(timeout=5)


_BROWSER_CLOSED_MARKERS = (
    "has been closed",
    "Browser closed",
    "Browser has been closed",
    "Connection closed",
    "Target page, context or browser has been closed",
)


class CamoufoxBrowser:
    def __init__(
        self,
        *,
        proxy_auth: ProxyAuth | None = None,
        mobile_proxy_auth: ProxyAuth | None = None,
        use_headless: bool = False,
        block_images: bool = False,
        browser_state: StorageState | None = None,
        launch_overrides: dict[str, object] | None = None,
        cache: Cache | None = None,
    ) -> None:
        self._browser_state = browser_state
        self._block_images = block_images
        self._cache = cache

        headless: bool | str = use_headless
        if platform.system() == "Linux" and not use_headless:
            headless = "virtual"

        self.proxy: Proxy | None = (
            Proxy.from_url(build_proxy_url(ProxyProvider.EVOMI, proxy_auth["username"], proxy_auth["key"]))
            if proxy_auth
            else None
        )
        self.mobile_proxy: Proxy | None = (
            Proxy.from_url(
                build_proxy_url(
                    ProxyProvider.EVOMI, mobile_proxy_auth["username"], mobile_proxy_auth["key"], mobile=True
                )
            )
            if mobile_proxy_auth
            else None
        )
        self._launch_options: dict[str, object] = {
            "headless": headless,
            "humanize": 2.0,
            "locale": ["en-US"],
            "enable_cache": False,
            "block_images": block_images,
            "os": OS_MAP.get(platform.system(), "linux"),
            "screen": Screen(min_width=1280, max_width=1920, min_height=800, max_height=1080),
        }
        # Allow overriding the binary path via env var (for Docker with direct download)
        cf_path = os.environ.get("CAMOUFOX_PATH")
        if cf_path:
            self._launch_options["executable_path"] = cf_path
            self._launch_options["ff_version"] = os.environ.get("CAMOUFOX_VERSION", "146")
        if launch_overrides:
            self._launch_options.update(launch_overrides)
        self._os = str(self._launch_options.pop("os", OS_MAP.get(platform.system(), "linux")))
        self._closed = False
        self._engine = _DaemonEngine()
        self._browser: Browser | None = None
        self._scraped_url_count: int = 0
        self._proxy_recheck_lock = asyncio.Lock()
        self._proxy_rechecked = False
        self._proxy_failure: str | None = None

        self._engine.start_event.wait()
        asyncio.run_coroutine_threadsafe(self._async_init(), self._engine.loop).result()

    async def _async_init(self) -> None:
        self._browser = await AsyncNewBrowser(  # type: ignore[call-overload]
            self._engine.playwright,
            os=self._os,
            i_know_what_im_doing=True,
            geoip=False,
            **self._launch_options,
        )

        # Validate proxy credentials so callers can rely on `has_proxy` to gate retry logic.
        if self.proxy is not None and not await self._validate_proxy(self.proxy):
            logger.warning("camoufox.proxy_validation_failed: disabling proxy")
            self.proxy = None
        self.has_proxy: bool = self.proxy is not None

        if self.mobile_proxy is not None and not await self._validate_proxy(self.mobile_proxy):
            logger.warning("camoufox.mobile_proxy_validation_failed: disabling mobile proxy")
            self.mobile_proxy = None
        self.has_mobile_proxy: bool = self.mobile_proxy is not None

        self._shared_ctx: BrowserContext = await AsyncNewContext(
            self._browser,
            ignore_https_errors=True,
            extra_http_headers={"accept-encoding": "identity"},
        )

    async def _validate_proxy(self, proxy: Proxy) -> bool:
        """Issue a quick request through the proxy to confirm creds work."""
        if not self._browser:
            return False

        key = _proxy_cache_key(proxy)
        if self._cache is not None:
            with suppress(Exception):
                if await asyncio.to_thread(self._cache.get, key):
                    return True

        try:
            await self._check_proxy(proxy, self._browser)
        except Exception as e:
            # Only reached after tenacity exhausts its retries — a persistent failure.
            logger.warning("camoufox.proxy_check_failed", extra={"error": str(e)})
            return False

        if self._cache is not None:
            with suppress(Exception):
                await asyncio.to_thread(self._cache.set, key, "1", _PROXY_VALIDATION_TTL_SEC)
        return True

    async def recheck_proxy(self) -> str | None:
        """Re-checks the proxy past the cache, once per browser; on failure disables it and returns why."""
        async with self._proxy_recheck_lock:
            if self._proxy_rechecked or self.proxy is None or self._browser is None:
                return self._proxy_failure
            try:
                await self._check_proxy(self.proxy, self._browser)
            except Exception as e:
                logger.warning("camoufox.proxy_recheck_failed: disabling proxy", extra={"error": str(e)})
                if self._cache is not None:
                    # Cache has no delete; an empty value reads as not validated.
                    with suppress(Exception):
                        await asyncio.to_thread(self._cache.set, _proxy_cache_key(self.proxy), "", 1)
                self._proxy_failure = str(e)
                self.proxy = None
                self.has_proxy = False
            self._proxy_rechecked = True
            return self._proxy_failure

    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=1, max=8),
        retry=retry_if_exception_type(Exception),
        reraise=True,
    )
    async def _check_proxy(self, proxy: Proxy, browser: Browser) -> None:
        ctx: BrowserContext | None = None
        try:
            ctx = await AsyncNewContext(
                browser,
                proxy=proxy.to_playwright(),
                ignore_https_errors=True,
            )
            response = await ctx.request.get("https://api.ipify.org/?format=json", timeout=10_000)
            if not response.ok:
                raise RuntimeError(f"proxy check returned HTTP {response.status}")
        finally:
            if ctx is not None:
                with suppress(Exception):
                    await ctx.close()

    @property
    def pid(self) -> int | None:
        """PID of the browser process, or None if not running."""
        try:
            return self._engine.playwright._connection._transport._proc.pid  # type: ignore[attr-defined, no-any-return]
        except Exception:
            return None

    def memory_mb(self) -> float:
        """Total RSS of the camoufox process tree in MB."""
        p = self.pid
        return _process_tree_rss_mb(p) if p else 0.0

    @property
    def scraped_url_count(self) -> int:
        return self._scraped_url_count

    def record_scrape(self) -> None:
        self._scraped_url_count += 1

    def check_alive(self) -> bool:
        if self._closed or self._browser is None:
            return False
        if not self._engine.thread.is_alive() or not self._engine.loop.is_running():
            return False
        return self._browser.is_connected()

    async def _new_context(self, browser: Browser, **kwargs: Any) -> BrowserContext:
        try:
            return await AsyncNewContext(browser, **kwargs)
        except Exception as e:
            msg = str(e)
            if any(m in msg for m in _BROWSER_CLOSED_MARKERS):
                self._closed = True
                raise BrowserClosedError(f"camoufox new_context failed: {msg}") from e
            raise

    async def async_new_page(
        self,
        *,
        use_proxy: bool = False,
        use_mobile: bool = False,
        accept_downloads: bool = False,
        proxy_session_id: str | None = None,
    ) -> BrowserPageSession:
        if self._browser is None:
            raise RuntimeError("Browser not started")

        ctx_kwargs: dict[str, Any] = {
            "ignore_https_errors": True,
            "accept_downloads": accept_downloads,
            "extra_http_headers": {"accept-encoding": "identity"},
        }

        active_proxy = self.mobile_proxy if (use_mobile and self.mobile_proxy) else self.proxy

        if use_proxy and active_proxy and proxy_session_id:
            proxy_dict = build_sticky_proxy(active_proxy, proxy_session_id)
            ctx = await self._new_context(
                self._browser,
                proxy=proxy_dict,
                **ctx_kwargs,
            )
            page = await ctx.new_page()
            page.set_default_timeout(30_000)
            return BrowserPageSession(page, ctx, shared=False)

        if use_proxy and active_proxy:
            ctx = await self._new_context(
                self._browser,
                proxy=active_proxy.to_playwright(),
                **ctx_kwargs,
            )
            page = await ctx.new_page()
            page.set_default_timeout(30_000)
            return BrowserPageSession(page, ctx, shared=False)

        if use_proxy and not active_proxy:
            logger.warning("camoufox.proxy_unavailable: falling back to no-proxy")

        ctx = await self._new_context(self._browser, **ctx_kwargs)
        page = await ctx.new_page()
        page.set_default_timeout(60_000)
        return BrowserPageSession(page, ctx, shared=False)

    async def async_release_page(self, page: BrowserPageSession) -> None:
        await page.close()

    def execute(self, coro: Any) -> Any:
        self._engine.start_event.wait()
        future = asyncio.run_coroutine_threadsafe(coro, self._engine.loop)
        return future.result()

    def inject_cookies(self, cookies: Sequence[SetCookieParam]) -> None:
        pass

    @property
    def context(self) -> BrowserContext | None:
        return None

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._browser:
            with suppress(Exception):
                asyncio.run_coroutine_threadsafe(self._browser.close(), self._engine.loop).result(timeout=10)
            self._browser = None
        self._engine.stop()

    def __del__(self) -> None:
        self.close()


class ProxyAuth(TypedDict):
    username: str
    key: str
