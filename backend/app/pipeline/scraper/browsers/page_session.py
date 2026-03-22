from __future__ import annotations

import asyncio
from collections.abc import Sequence
from contextlib import suppress
from typing import TYPE_CHECKING, Literal

import hrequests
from hrequests.exceptions import JavascriptException
from playwright._impl._api_structures import SetCookieParam

if TYPE_CHECKING:
    from hrequests.parser import Element
    from playwright.async_api import BrowserContext, Page

    from app.pipeline.scraper.browsers.camoufox_browser import BrowserInstance

WaitUntil = Literal["commit", "domcontentloaded", "load", "networkidle"]


class BrowserPageSession:
    """Async wrapper around a Playwright page + context pair, with reference to its browser."""

    def __init__(self, page: Page, context: BrowserContext, *, browser: BrowserInstance | None = None) -> None:
        self._page = page
        self._context = context
        self.browser = browser
        self.status_code: int | None = None

    async def goto(
        self,
        url: str,
        *,
        timeout: float = 60_000,
        wait_until: WaitUntil = "domcontentloaded",
    ) -> object:
        resp = await self._page.goto(url, timeout=timeout, wait_until=wait_until)
        self.status_code = resp.status if resp else None
        return resp

    async def get_content(self) -> str:
        return await self._page.content()

    def get_url(self) -> str:
        return self._page.url

    async def get_html(self) -> hrequests.parser.HTML:
        content = await self.get_content()
        return hrequests.parser.HTML(url=self.get_url(), html=content)

    async def evaluate(self, script: str, arg: str | None = None) -> object:
        try:
            return await self._page.evaluate(script, arg=arg)
        except Exception as e:
            raise JavascriptException("Javascript eval exception") from e

    async def find(self, selector: str) -> Element | None:
        html = await self.get_html()
        return html.find(selector)

    async def find_all(self, selector: str) -> list[Element]:
        html = await self.get_html()
        return html.find_all(selector)

    async def click(self, selector: str) -> None:
        await self._page.click(selector)

    async def mouse_hold(self, x: float, y: float, duration: float = 10) -> None:
        await self._page.mouse.move(x, y)
        await self._page.mouse.down()
        await asyncio.sleep(duration)
        await self._page.mouse.up()

    async def inject_cookies(self, cookies: Sequence[SetCookieParam]) -> None:
        if self._context is not None:
            await self._context.add_cookies(cookies)

    async def set_content(self, html: str) -> None:
        await self._page.set_content(html)

    async def close(self) -> None:
        """Close page and its context."""
        with suppress(Exception):
            await self._page.close()
        with suppress(Exception):
            await self._context.close()
