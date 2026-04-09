"""Single Camoufox browser that supports concurrent page creation."""

from __future__ import annotations

import asyncio
import logging
import os
import platform
from collections.abc import Sequence
from contextlib import suppress
from threading import Event, Lock, Thread
from typing import TYPE_CHECKING, Any, TypedDict

import psutil
from browserforge.fingerprints import Screen
from camoufox.async_api import _resolve_proxy_geo

if TYPE_CHECKING:
    from concurrent.futures import Future

    from playwright._impl._api_structures import SetCookieParam
    from playwright.async_api import Browser, BrowserContext, StorageState

from camoufox.async_api import AsyncNewBrowser, AsyncNewContext
from hrequests.browser.engine import BrowserEngine, assert_browser
from hrequests.browser.proxy import Proxy
from hrequests.proxies import evomi

from .page_session import BrowserPageSession

logger = logging.getLogger(__name__)

OS_MAP = {"Linux": "linux", "Darwin": "macos", "Windows": "windows"}
MAX_MEMORY_MB = 3200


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
            import signal

            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                proc.kill()
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(timeout=5)


class CamoufoxBrowser:
    def __init__(
        self,
        *,
        proxy_auth: ProxyAuth | None = None,
        use_headless: bool = False,
        block_images: bool = False,
        browser_state: StorageState | None = None,
    ) -> None:
        self._browser_state = browser_state
        self._block_images = block_images

        headless: bool | str = use_headless
        if platform.system() == "Linux" and not use_headless:
            headless = "virtual"

        self._proxy: Proxy | None = (
            Proxy.from_url(str(evomi.ResidentialProxy(username=proxy_auth["username"], key=proxy_auth["key"])))
            if proxy_auth
            else None
        )
        self._launch_options: dict[str, object] = {
            "headless": headless,
            "humanize": 2.0,
            "locale": ["en-US"],
            "enable_cache": False,
            "block_images": block_images,
            "screen": Screen(max_width=1920, max_height=1080),
        }
        # Allow overriding the binary path via env var (for Docker with direct download)
        cf_path = os.environ.get("CAMOUFOX_PATH")
        if cf_path:
            self._launch_options["executable_path"] = cf_path
            self._launch_options["ff_version"] = os.environ.get("CAMOUFOX_VERSION", "146")
        self._closed = False
        self._engine = _DaemonEngine()
        self._browser: Browser | None = None

        self._engine.start_event.wait()
        asyncio.run_coroutine_threadsafe(self._async_init(), self._engine.loop).result()

    async def _async_init(self) -> None:
        os_name = OS_MAP.get(platform.system(), "linux")
        self._browser = await AsyncNewBrowser(  # type: ignore[call-overload]
            self._engine.playwright,
            os=os_name,
            i_know_what_im_doing=True,
            geoip=False,
            **self._launch_options,
        )
        # Cache proxy geo once at startup — avoids a blocking HTTP call to ip-api.com
        # through the proxy for every page creation.
        self._cached_webrtc_ip: str | None = None
        self._cached_timezone: str | None = None
        self.has_proxy: bool = False
        if self._proxy:
            try:
                geo = await _resolve_proxy_geo(self._proxy.to_playwright())
                self._cached_webrtc_ip = geo.get("ip")
                self._cached_timezone = geo.get("timezone")
                self.has_proxy = bool(self._cached_webrtc_ip)
            except Exception:
                logger.warning("camoufox.proxy_unavailable: geo resolution failed")

        self._shared_ctx: BrowserContext = await AsyncNewContext(
            self._browser,
            ignore_https_errors=True,
            extra_http_headers={"accept-encoding": "identity"},
        )

    @property
    def pid(self) -> int | None:
        """PID of the browser process, or None if not running."""
        try:
            return self._engine.playwright._connection._transport._proc.pid  # type: ignore[attr-defined, no-any-return]
        except Exception:
            return None

    def memory_mb(self) -> float:
        """Total RSS of the browser process tree in MB."""
        p = self.pid
        return _process_tree_rss_mb(p) if p else 0.0

    async def async_new_page(self, *, use_proxy: bool = False, accept_downloads: bool = False) -> BrowserPageSession:
        if self._browser is None:
            raise RuntimeError("Browser not started")

        # No proxy, or proxy unavailable → create fresh context each time
        # to avoid state accumulation that triggers bot detection.
        if not use_proxy or not self._proxy or (use_proxy and not self._cached_webrtc_ip):
            if use_proxy and not self._cached_webrtc_ip:
                logger.warning("camoufox.proxy_unavailable: falling back to no-proxy")
            ctx = await AsyncNewContext(
                self._browser,
                ignore_https_errors=True,
                extra_http_headers={"accept-encoding": "identity"},
            )
            page = await ctx.new_page()
            return BrowserPageSession(page, ctx, shared=False)

        # Proxy requested → create a fresh context so the residential IP rotates per request.
        # Pass cached webrtc_ip + timezone to bypass AsyncNewContext's blocking geo lookup.
        ctx_kwargs: dict[str, Any] = {
            "ignore_https_errors": True,
            "accept_downloads": accept_downloads,
            "extra_http_headers": {"accept-encoding": "identity"},
        }
        if self._cached_timezone:
            ctx_kwargs["timezone_id"] = self._cached_timezone
        ctx = await AsyncNewContext(
            self._browser,
            proxy=self._proxy.to_playwright(),
            webrtc_ip=self._cached_webrtc_ip or "",
            **ctx_kwargs,
        )
        page = await ctx.new_page()
        page.set_default_timeout(60_000)  # 60s default for all Playwright operations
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
