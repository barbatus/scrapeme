"""Pool of Camoufox browser instances."""

from __future__ import annotations

import asyncio
import logging
import os
import platform
import subprocess
from collections.abc import Sequence
from contextlib import suppress
from dataclasses import dataclass
from threading import Event, Lock, Thread
from typing import TYPE_CHECKING, Any, TypedDict

import psutil
from browserforge.fingerprints import Screen

if TYPE_CHECKING:
    from concurrent.futures import Future

    from playwright._impl._api_structures import SetCookieParam
    from playwright.async_api import Browser, BrowserContext, StorageState

from camoufox.async_api import AsyncNewBrowser
from hrequests.browser.engine import BrowserEngine, assert_browser
from hrequests.browser.proxy import Proxy
from hrequests.proxies import evomi

from .page_session import BrowserPageSession

logger = logging.getLogger(__name__)

OS_MAP = {"Linux": "linux", "Darwin": "macos", "Windows": "windows"}
POOL_SIZE = 4
MAX_TOTAL_MEMORY_MB = 4500
MB = 1024 * 1024


@dataclass
class BrowserMemory:
    rss_mb: float
    uss_mb: float | None = None
    pss_mb: float | None = None


def get_process_tree_memory(pid: int) -> BrowserMemory:
    """Return memory for a browser root process + all descendants."""
    try:
        root = psutil.Process(pid)
    except psutil.NoSuchProcess:
        return BrowserMemory(rss_mb=0.0)

    procs = [root] + root.children(recursive=True)
    rss = 0
    uss = 0
    pss = 0
    uss_seen = False
    pss_seen = False

    for proc in procs:
        try:
            rss += proc.memory_info().rss
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
        try:
            full = proc.memory_full_info()
            if hasattr(full, "uss"):
                uss += getattr(full, "uss", 0) or 0
                uss_seen = True
            if hasattr(full, "pss"):
                pss += getattr(full, "pss", 0) or 0
                pss_seen = True
        except (psutil.AccessDenied, psutil.NoSuchProcess, AttributeError):
            pass

    return BrowserMemory(
        rss_mb=rss / MB,
        uss_mb=(uss / MB) if uss_seen else None,
        pss_mb=(pss / MB) if pss_seen else None,
    )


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


class BrowserInstance:
    """One camoufox browser. Tracks its Firefox PID for memory monitoring."""

    def __init__(
        self,
        engine: _DaemonEngine,
        launch_options: dict[str, object],
        proxy: Proxy | None,
    ) -> None:
        self.engine = engine
        self._proxy = proxy
        self._launch_options = launch_options
        self._browser: Browser | None = None
        self.pid: int | None = None

        before = self.camoufox_pids()
        engine.start_event.wait()
        asyncio.run_coroutine_threadsafe(self._async_init(), engine.loop).result()
        after = self.camoufox_pids()
        new_pids = after - before
        if new_pids:
            self.pid = new_pids.pop()

    @classmethod
    async def create(
        cls,
        engine: _DaemonEngine,
        launch_options: dict[str, object],
        proxy: Proxy | None,
    ) -> BrowserInstance:
        """Create from within the engine's event loop."""
        inst = cls.__new__(cls)
        inst.engine = engine
        inst._proxy = proxy
        inst._launch_options = launch_options
        before = cls.camoufox_pids()
        await inst._async_init()
        after = cls.camoufox_pids()
        new_pids = after - before
        if new_pids:
            inst.pid = new_pids.pop()
        return inst

    @staticmethod
    def camoufox_pids() -> set[int]:
        try:
            r = subprocess.run(  # noqa S603
                ["pgrep", "-f", "camoufox.*-juggler-pipe"],  # noqa S607
                capture_output=True,
                text=True,
                timeout=2,
            )
            return {int(p) for p in r.stdout.strip().split() if p}
        except Exception:
            return set()

    async def _async_init(self) -> None:
        os_name = OS_MAP.get(platform.system(), "linux")
        proxy_pw = self._proxy.to_playwright() if self._proxy else None
        self._browser = await AsyncNewBrowser(  # type: ignore[call-overload]
            self.engine.playwright,
            os=os_name,
            i_know_what_im_doing=True,
            geoip=bool(proxy_pw),
            proxy=proxy_pw,
            **self._launch_options,
        )

    async def async_new_page(self) -> BrowserPageSession:
        if self._browser is None:
            raise RuntimeError("Browser not started")
        ctx = await self._browser.new_context(
            ignore_https_errors=True, extra_http_headers={"accept-encoding": "identity"}
        )
        page = await ctx.new_page()
        return BrowserPageSession(page, ctx, browser=self)

    def memory(self) -> BrowserMemory:
        """Get memory of this browser's process tree."""
        if not self.pid:
            return BrowserMemory(rss_mb=0.0)
        return get_process_tree_memory(self.pid)

    async def async_stop(self) -> None:
        """Close browser via playwright."""
        if self._browser:
            with suppress(Exception):
                await self._browser.close()
            self._browser = None


class CamoufoxBrowserPool:
    """Async pool of browser instances."""

    def __init__(
        self,
        *,
        proxy_auth: ProxyAuth | None = None,
        use_headless: bool = False,
        browser_state: StorageState | None = None,
        pool_size: int = POOL_SIZE,
    ) -> None:
        self._pool: asyncio.Queue[BrowserInstance] = asyncio.Queue()
        self._pool_size = pool_size
        self._browser_state = browser_state
        self._checked_out = 0
        self._recycle_pending = False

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
            "block_images": True,
            "screen": Screen(max_width=1920, max_height=1080),
        }
        self._closed = False
        self._engine = _DaemonEngine()

        for _ in range(pool_size):
            self._pool.put_nowait(self._create_browser())

    def _create_browser(self) -> BrowserInstance:
        return BrowserInstance(self._engine, self._launch_options, self._proxy)

    async def async_new_page(self, *, use_proxy: bool = False) -> BrowserPageSession:
        browser = await self._pool.get()
        self._checked_out += 1
        try:
            return await browser.async_new_page()
        except Exception:
            self._checked_out -= 1
            with suppress(Exception):
                await browser.async_stop()
            self._pool.put_nowait(self._create_browser())
            raise

    async def async_release_page(self, page: BrowserPageSession) -> None:
        """Close page+context, return browser to pool. Recycle all if over memory limit."""
        await page.close()
        self._checked_out -= 1

        if page.browser is not None:
            if self._recycle_pending:
                with suppress(Exception):
                    await page.browser.async_stop()
            else:
                self._pool.put_nowait(page.browser)

        if self._recycle_pending and self._checked_out == 0:
            await self._do_recycle()
            return

        if not self._recycle_pending:
            total_mb = await asyncio.to_thread(self._total_memory_mb)
            if total_mb > MAX_TOTAL_MEMORY_MB:
                if self._checked_out == 0:
                    logger.info("browser_pool.recycling_all", extra={"total_mb": round(total_mb)})
                    await self._do_recycle()
                else:
                    logger.info(
                        "browser_pool.recycle_deferred",
                        extra={"total_mb": round(total_mb), "checked_out": self._checked_out},
                    )
                    self._recycle_pending = True

    def _total_memory_mb(self) -> float:
        """Sum RSS of all browser instances via psutil."""
        try:
            pids = BrowserInstance.camoufox_pids()
            total = 0.0
            for pid in pids:
                mem = get_process_tree_memory(pid)
                total += mem.rss_mb
            return total
        except Exception:
            return 0.0

    async def _do_recycle(self) -> None:
        """Kill all browsers in the pool and create fresh ones."""
        self._recycle_pending = False
        browsers: list[BrowserInstance] = []
        while not self._pool.empty():
            try:
                browsers.append(self._pool.get_nowait())
            except Exception:
                break
        for b in browsers:
            await b.async_stop()
        logger.info("browser_pool.recycled", extra={"killed": len(browsers), "creating": self._pool_size})
        for _ in range(self._pool_size):
            b = await BrowserInstance.create(self._engine, self._launch_options, self._proxy)
            self._pool.put_nowait(b)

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

        async def close_all() -> None:
            while not self._pool.empty():
                with suppress(Exception):
                    browser = self._pool.get_nowait()
                    await browser.async_stop()

        with suppress(Exception):
            future = asyncio.run_coroutine_threadsafe(close_all(), self._engine.loop)
            future.result(timeout=10)
        self._engine.stop()

    def __del__(self) -> None:
        self.close()


class ProxyAuth(TypedDict):
    username: str
    key: str
