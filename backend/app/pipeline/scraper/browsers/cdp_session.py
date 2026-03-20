from __future__ import annotations

import asyncio
import logging
import time
from asyncio import iscoroutine
from collections.abc import Callable
from http.client import responses as status_codes
from typing import Any

import hrequests
from hrequests.browser.browser import ERROR, BrowserEngine, BrowserObjectWrapper
from hrequests.browser.engine import AbstractBrowserClient
from hrequests.client import CaseInsensitiveDict
from hrequests.cookies import RequestsCookieJar, cookiejar_to_list, list_to_cookiejar
from hrequests.exceptions import JavascriptException
from hrequests.response import Response as HResponse
from hrequests.session import TLSSession
from playwright.async_api import BrowserContext

from app.pipeline.scraper.browsers import BlockingRoutesMixin

logger = logging.getLogger(__name__)


class ChromeBrowserClient(AbstractBrowserClient):
    async def _start_context(self, **launch_args: object) -> BrowserContext:
        """Create a new CDP browser context."""
        try:
            cmd = self.engine.playwright.chromium.connect_over_cdp(**launch_args)
        except TypeError as exc:
            raise TypeError("Unsupported parameters passed to CDP browser.") from exc
        browser = await cmd

        # Add pointer to the objects list to delete on shutdown
        self.main_browser = browser

        return await browser.new_context()


class CDPSession(BlockingRoutesMixin):
    """Browser session that connects to an existing Chrome instance via CDP."""

    def __init__(
        self,
        *,
        session: TLSSession | None = None,
        resp: HResponse | None = None,
        endpoint_url: str,
        engine: BrowserEngine | None = None,
        **launch_options: object,
    ) -> None:
        self.session: TLSSession | None = session
        self.resp: HResponse | None = resp

        if engine:
            self.engine = engine
            self.temp_engine = False
        else:
            self.engine = BrowserEngine(browser_type="chrome")
            self.temp_engine = True

        self._headers: dict[str, str] | None = None
        self.context: BrowserObjectWrapper | None = None

        self.status_code: int | None
        if self.resp is not None:
            self.status_code = self.resp.status_code
        else:
            self.status_code = None

        self._closed: bool = False

        self.launch_options: dict[str, object] = dict(launch_options)
        self.launch_options["endpoint_url"] = endpoint_url

        self.start()

    def start(self) -> None:
        asyncio.run(self.__start())

    async def __start(self) -> None:
        self.client = await ChromeBrowserClient(
            engine=self.engine,
            **self.launch_options,
        )
        self.context = self.client.context
        self.page = self.client.new_page()

    def shutdown(self) -> None:
        self._closed = True
        self.client.stop()
        if self.temp_engine:
            self.engine.stop()

    def __enter__(self) -> CDPSession:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def goto(
        self,
        url: str,
        timeout: float = 180_000,
        wait_until: str = "domcontentloaded",
    ) -> object:
        """Navigate to a URL."""
        self._install_blocking_routes(self.context, url)
        resp = self.page.goto(url, timeout=timeout, wait_until=wait_until)
        self.status_code = resp.status
        return resp

    def awaitSelector(self, selector: str, *, timeout: float = 30) -> None:
        """Wait for a selector to exist."""
        self.page.wait_for_function(
            "selector => !!document.querySelector(selector)",
            arg=selector,
            timeout=int(timeout * 1e3),
        )

    def getContent(self) -> str:
        """Get the page content."""
        return str(self.page.content())

    def getCookies(self) -> RequestsCookieJar:
        """Get the page cookies."""
        if self.context is None:
            return RequestsCookieJar()
        browser_cookies: list[dict[str, object]] = self.context.cookies()
        return list_to_cookiejar(browser_cookies)

    def mouse_hold(self, x: float, y: float, duration: float = 10) -> None:
        """Move to (x, y), press mouse, hold for *duration* seconds, then release."""

        pw_page = self.page
        engine: BrowserEngine = object.__getattribute__(pw_page, "_engine")
        mouse = object.__getattribute__(pw_page, "_obj").mouse

        async def _press() -> None:
            await mouse.move(x, y)
            await mouse.down()

        async def _release() -> None:
            await mouse.up()

        engine.execute(_press)
        time.sleep(duration)
        engine.execute(_release)

    def evaluate(self, script: str, arg: str | None = None) -> Any:
        """Evaluate and return javascript."""
        try:
            return self.page.evaluate(script, arg=arg)
        except ERROR as e:
            raise JavascriptException("Javascript eval exception") from e

    @property
    def url(self) -> str:
        """Get the page url."""
        return str(self.page.url)

    @url.setter
    def url(self, url: str) -> None:
        """Go to page url."""
        self.goto(url)

    @property
    def headers(self) -> CaseInsensitiveDict:
        """Get the page headers."""
        if self._headers:
            return CaseInsensitiveDict(self._headers)
        ua = self.evaluate("navigator.userAgent")
        return CaseInsensitiveDict({"User-Agent": str(ua)})

    @headers.setter
    def headers(self, headers: dict[str, str] | CaseInsensitiveDict) -> None:
        """Set headers."""
        self.setHeaders(headers)

    @property
    def content(self) -> str:
        """Get the page content."""
        return self.getContent()

    @property
    def cookies(self) -> RequestsCookieJar:
        """Get the context cookies."""
        return self.getCookies()

    @cookies.setter
    def cookies(self, cookiejar: RequestsCookieJar) -> None:
        """Set the context cookies."""
        self.setCookies(cookiejar)

    @property
    def html(self) -> hrequests.parser.HTML:
        """Get the page html as an HTML object."""
        return hrequests.parser.HTML(session=self, url=self.url, html=self.content)

    @property
    def text(self) -> str:
        """Get the page text."""
        return self.getContent()

    @property
    def find(self) -> Callable[..., hrequests.BrowserElement | None]:
        return self.html.find

    @property
    def find_all(self) -> Callable[..., list[hrequests.BrowserElement]]:
        return self.html.find_all

    @property
    def reason(self) -> str | None:
        if self.status_code is not None:
            return status_codes[self.status_code]
        return None

    def setHeaders(self, headers: dict[str, str] | CaseInsensitiveDict) -> None:
        """Set the browser headers."""
        self._headers = {
            **headers,
            **{k: ", ".join(v) for k, v in headers.items() if isinstance(v, list)},
        }
        if self.context is not None:
            self.context.set_extra_http_headers(self._headers)

    def loadText(self, text: str) -> None:
        self.page.set_content(text)
        self.page.wait_for_load_state("domcontentloaded")

    def setCookies(self, cookiejar: RequestsCookieJar) -> None:
        if self.context is None:
            return
        cookie_renders = cookiejar_to_list(cookiejar)
        self.context.add_cookies(cookie_renders)

    def inject_cookies(self, cookies: list[dict[str, object]]) -> None:
        """Inject cookies into the browser context (compatible with CamoufoxSession)."""
        if self.context is None:
            return
        self.context.add_cookies(cookies)

    def run(self, fn: Callable[..., object], *args: object, **kwargs: object) -> object:
        """Takes an async function and passes it to the engine to execute."""

        async def task() -> None:
            result = fn(self.page._obj, *args, **kwargs)
            if iscoroutine(result):
                await result

        return self.engine.execute(task)

    def close(self) -> None:
        if self._closed:
            return
        if self.context is None:
            raise RuntimeError("Browser context was not initialized")
        try:
            cookiejar = self.getCookies()
            if self.session:
                self.session.cookies = cookiejar
            if self.resp is not None:
                self.resp.cookies = cookiejar
                self.resp.raw = self.page.content()
                self.resp.url = self.page.url
                self.resp.status_code = self.status_code
        except Exception:
            logger.warning("CDP: Error closing browser session")
            pass
        self.shutdown()

    def __del__(self) -> None:
        self.close()
