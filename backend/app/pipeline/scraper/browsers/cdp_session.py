"""CDP browser pool — multiple connections to Chrome via CDP on a shared event loop."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Sequence
from contextlib import suppress
from threading import Event, Thread
from typing import TYPE_CHECKING, Any

from playwright.async_api import BrowserContext, async_playwright

from .page_session import BrowserPageSession

if TYPE_CHECKING:
    from collections.abc import Coroutine

    from playwright._impl._api_structures import SetCookieParam

logger = logging.getLogger(__name__)

CDP_POOL_SIZE = 3


class CDPBrowserPool:
    """Pool of CDP browser connections on a shared event loop."""

    def __init__(self, *, endpoint_url: str, size: int = CDP_POOL_SIZE) -> None:
        self._endpoint_url = endpoint_url
        self._size = size
        self._loop = asyncio.new_event_loop()
        self._ready = Event()
        self._closed = False
        self._failed = False
        self._pool: asyncio.Queue[BrowserContext] = asyncio.Queue()
        self.has_proxy: bool = True
        self.has_mobile_proxy: bool = False

        self._thread = Thread(target=self._run_loop, name=f"CDPPool-{id(self)}", daemon=True)
        self._thread.start()
        self._ready.wait()
        if self._failed:
            raise RuntimeError("CDP pool failed to start")

    def _run_loop(self) -> None:
        asyncio.set_event_loop(self._loop)
        try:
            self._loop.run_until_complete(self._async_start())
        except Exception:
            logger.warning("cdp_pool.start_failed", exc_info=True)
            self._failed = True
            self._ready.set()
            return
        self._ready.set()
        self._loop.run_forever()

    async def _async_start(self) -> None:
        self._pw = await async_playwright().start()
        logger.info("cdp_pool.filling", extra={"size": self._size})
        for _ in range(self._size):
            browser = await self._pw.chromium.connect_over_cdp(endpoint_url=self._endpoint_url)
            ctx = await browser.new_context()
            self._pool.put_nowait(ctx)
        logger.info("cdp_pool.ready")

    def record_scrape(self) -> None:
        pass

    async def async_new_page(
        self,
        *,
        use_proxy: bool = False,
        use_mobile: bool = False,
        accept_downloads: bool = False,
        proxy_session_id: str | None = None,
    ) -> BrowserPageSession:
        ctx = await self._pool.get()
        page = await ctx.new_page()
        return BrowserPageSession(page, ctx)

    async def async_release_page(self, page: BrowserPageSession) -> None:
        """Close page and return context to pool."""
        ctx = page.context
        with suppress(Exception):
            await page.page.close()
        self._pool.put_nowait(ctx)

    def execute(self, coro: Coroutine[Any, Any, Any]) -> Any:
        self._ready.wait()
        future = asyncio.run_coroutine_threadsafe(coro, self._loop)
        return future.result(timeout=300)

    def inject_cookies(self, cookies: Sequence[SetCookieParam]) -> None:
        pass

    @property
    def context(self) -> BrowserContext | None:
        return None

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        with suppress(Exception):
            self._loop.call_soon_threadsafe(self._loop.stop)
            self._thread.join(timeout=5)

    def __del__(self) -> None:
        self.close()
