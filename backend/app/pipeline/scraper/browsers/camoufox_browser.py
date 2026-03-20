from __future__ import annotations

import asyncio
import platform
import time
from contextlib import suppress
from threading import Event, Lock, Thread
from typing import TYPE_CHECKING, Any, TypedDict

if TYPE_CHECKING:
    from concurrent.futures import Future

import hrequests
from camoufox.async_api import AsyncNewBrowser
from hrequests import BrowserSession
from hrequests.browser.engine import BrowserEngine, assert_browser
from hrequests.browser.firefox import FirefoxBrowserClient
from hrequests.proxies import evomi

from app.pipeline.scraper.browsers import BlockingRoutesMixin


class _DaemonEngine(BrowserEngine):
    """BrowserEngine whose thread is daemonic — won't block process exit."""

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
            for future in self.running_futures:
                if not future.done():
                    future.cancel()
        with suppress(Exception):
            self.playwright._connection._transport._proc.kill()  # type: ignore[attr-defined]
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(timeout=5)


class _StatefulFirefoxClient(FirefoxBrowserClient):
    """FirefoxBrowserClient that passes storage_state to new_context."""

    def __init__(self, browser_state: dict[str, Any] | None = None, **kwargs: Any) -> None:
        self._browser_state = browser_state
        super().__init__(**kwargs)

    async def _start_context(self, **launch_args: Any) -> Any:
        launch_args.pop("browser_state", None)
        browser = await AsyncNewBrowser(  # type: ignore[call-overload]
            self.engine.playwright,
            geoip=launch_args.get("geoip", bool(self.proxy)),
            proxy=self.proxy,
            ff_version=launch_args.pop("version", None),
            i_know_what_im_doing=True,
            **launch_args,
        )
        self.main_browser = browser
        return await browser.new_context(
            ignore_https_errors=not self.verify,
            storage_state=self._browser_state,
        )


class CamoufoxSession(BlockingRoutesMixin, BrowserSession):
    """BrowserSession subclass with storage_state support and route blocking."""

    _browser_state: dict[str, Any] | None = None
    _block_resources: bool = True

    def __init__(
        self,
        *,
        browser_state: dict[str, Any] | None = None,
        block_resources: bool = True,
        **kwargs: Any,
    ) -> None:
        self._browser_state = browser_state
        self._block_resources = block_resources
        super().__init__(**kwargs)

    def inject_cookies(self, cookies: list[dict[str, object]]) -> None:
        if self.context:
            self.context.add_cookies(cookies)

    def goto(
        self,
        url: str,
        *,
        timeout: float = 180_000,
        wait_until: str = "domcontentloaded",
        **kwargs: object,
    ) -> object:
        if self._block_resources:
            self._install_blocking_routes(self.context, url)
        resp = self.page.goto(url, timeout=timeout, wait_until=wait_until)
        self.status_code = resp.status
        return resp

    def start(self) -> None:
        asyncio.run(self.__start_session())

    async def __start_session(self) -> None:
        proxy = self.proxy.to_playwright() if self.proxy else None
        client = await _StatefulFirefoxClient(
            browser_state=self._browser_state,
            engine=self.engine,
            proxy=proxy,
            verify=self.verify,
            **self.launch_options,
        )
        self.client = client
        self.context = client.context
        self.page = client.new_page()

    def mouse_hold(self, x: float, y: float, duration: float = 10) -> None:
        mouse = object.__getattribute__(self.page, "_obj").mouse

        async def _press() -> None:
            await mouse.move(x, y)
            await mouse.down()

        async def _release() -> None:
            await mouse.up()

        self.engine.execute(_press)
        time.sleep(duration)
        self.engine.execute(_release)


class ProxyAuth(TypedDict):
    username: str
    key: str


def get_camoufox_session(
    *,
    proxy_auth: ProxyAuth | None = None,
    use_headless: bool = False,
    browser_state: dict[str, object] | None = None,
    block_resources: bool = False,
) -> CamoufoxSession:
    """Create a new Camoufox browser session.

    When browser_state is provided, creates the context with storage_state
    to restore cookies + localStorage from a previous session.
    """
    engine = _DaemonEngine()
    session = hrequests.firefox.Session(timeout=30)
    headless: bool | str = use_headless
    if platform.system() == "Linux" and not use_headless:
        headless = "virtual"

    return CamoufoxSession(
        engine=engine,
        session=session,
        mock_human=True,
        headless=headless,
        humanize=True,
        locale=["en-US"],
        enable_cache=True,
        block_images=block_resources,
        block_resources=block_resources,
        browser_state=browser_state,
        proxy=evomi.ResidentialProxy(
            username=proxy_auth["username"],
            key=proxy_auth["key"],
        )
        if proxy_auth
        else None,
    )
