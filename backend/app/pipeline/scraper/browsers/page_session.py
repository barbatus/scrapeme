from __future__ import annotations

import asyncio
import secrets
from collections.abc import Iterable, Sequence
from contextlib import suppress
from typing import TYPE_CHECKING, Literal
from urllib.parse import urlparse

import hrequests
from hrequests.exceptions import JavascriptException
from playwright._impl._api_structures import SetCookieParam
from playwright.async_api import Route

if TYPE_CHECKING:
    from hrequests.parser import Element
    from playwright.async_api import BrowserContext, Page, Response

WaitUntil = Literal["commit", "domcontentloaded", "load", "networkidle"]

_sysrand = secrets.SystemRandom()


# Domains blocked unconditionally (ad networks, trackers, tag managers).
BLOCKED_HOSTS: frozenset[str] = frozenset(
    {
        "googletagmanager.com",
        "doubleclick.net",
        "googlesyndication.com",
        "google-analytics.com",
        "googleadservices.com",
        "taboola.com",
        "outbrain.com",
        "facebook.net",
        "amazon-adsystem.com",
        "adnxs.com",
    }
)

# Script hosts that must never be blocked (captcha/bot-check providers).
ALLOWED_SCRIPT_HOSTS: frozenset[str] = frozenset(
    {
        "captcha-delivery.com",
        "cloudflare.com",
        "google.com",
        "gstatic.com",
        "bing.com",
        "perimeterx.com",
        "perimeterx.net",
        "px-cdn.net",
    }
)


class BrowserPageSession:
    """Async wrapper around a Playwright page + context pair."""

    def __init__(self, page: Page, context: BrowserContext, *, shared: bool = False) -> None:
        self.page = page
        self.context = context
        self.status_code: int | None = None
        self.traffic_bytes: int = 0
        self._pending_sizes: list[asyncio.Task[None]] = []
        self._shared_context = shared
        page.on("response", self._on_response)

    def _on_response(self, response: Response) -> None:
        task = asyncio.ensure_future(self._record_size(response))
        self._pending_sizes.append(task)

    async def _record_size(self, response: Response) -> None:
        with suppress(Exception):
            sizes = await response.request.sizes()
            self.traffic_bytes += sizes["responseBodySize"] + sizes["responseHeadersSize"]

    async def flush_traffic(self) -> None:
        if self._pending_sizes:
            await asyncio.gather(*self._pending_sizes, return_exceptions=True)
            self._pending_sizes.clear()

    async def goto(
        self,
        url: str,
        *,
        timeout: float = 60_000,
        wait_until: WaitUntil = "domcontentloaded",
    ) -> object:
        resp = await self.page.goto(url, timeout=timeout, wait_until=wait_until)
        self.status_code = resp.status if resp else None
        return resp

    async def wait_for_load_state(
        self,
        state: Literal["domcontentloaded", "load", "networkidle"] = "load",
        timeout: float = 5_000,
    ) -> None:
        with suppress(Exception):
            await self.page.wait_for_load_state(state, timeout=timeout)

    async def get_content(self) -> str:
        return await self.page.content()

    def get_url(self) -> str:
        return self.page.url

    async def get_html(self) -> hrequests.parser.HTML:
        content = await self.get_content()
        return hrequests.parser.HTML(url=self.get_url(), html=content)

    async def evaluate(self, script: str, arg: str | None = None) -> object:
        try:
            return await self.page.evaluate(script, arg=arg)
        except Exception as e:
            raise JavascriptException("Javascript eval exception") from e

    async def find(self, selector: str) -> Element | None:
        html = await self.get_html()
        return html.find(selector)

    async def find_all(self, selector: str) -> list[Element]:
        html = await self.get_html()
        return html.find_all(selector)

    async def click(self, selector: str, timeout: float = 5_000) -> None:
        await self.page.click(selector, timeout=timeout)

    async def mouse_hold(self, x: float, y: float, duration: float = 10) -> None:
        await self.page.mouse.move(x, y)
        await self.page.mouse.down()
        # Simulate subtle human-like movement during hold
        elapsed = 0.0
        while elapsed < duration:
            step = _sysrand.uniform(0.3, 0.8)
            await asyncio.sleep(step)
            elapsed += step
            dx = _sysrand.uniform(-2, 2)
            dy = _sysrand.uniform(-2, 2)
            await self.page.mouse.move(x + dx, y + dy)
        await self.page.mouse.up()

    async def inject_cookies(self, cookies: Sequence[SetCookieParam]) -> None:
        if self.context is not None:
            await self.context.add_cookies(cookies)

    async def install_resource_blocking(
        self,
        *,
        block_images: bool = False,
        block_styles: bool = False,
        block_media: bool = False,
        block_scripts: bool = False,
        extra_blocked_hosts: Iterable[str] = (),
    ) -> None:
        """Block selected resource types via page-level route interception."""
        blocked: set[str] = set()
        if block_images:
            blocked.add("image")
        if block_styles:
            blocked.add("font")
            blocked.add("stylesheet")
        if block_media:
            blocked.add("media")
        extra_hosts: tuple[str, ...] = tuple(extra_blocked_hosts)
        if not blocked and not block_scripts and not extra_hosts:
            return

        first_party_domain: list[str] = []  # mutable container for closure

        def is_allowed(req_host: str) -> bool:
            if any(req_host == h or req_host.endswith(f".{h}") for h in ALLOWED_SCRIPT_HOSTS):
                return True
            if first_party_domain:
                fp = first_party_domain[0]
                return req_host == fp or req_host.endswith(f".{fp}")
            return False

        async def handler(route: Route) -> None:
            rtype = route.request.resource_type
            req_host = urlparse(route.request.url).hostname or ""
            # Capture the page domain from the first document request
            if rtype == "document" and not first_party_domain:
                parts = req_host.rsplit(".", 2)
                first_party_domain.append(".".join(parts[-2:]) if len(parts) >= 2 else req_host)
            # Always block known ad/tracker domains
            if any(req_host == h or req_host.endswith(f".{h}") for h in BLOCKED_HOSTS):
                await route.abort()
                return
            if extra_hosts and any(req_host == h or req_host.endswith(f".{h}") for h in extra_hosts):
                await route.abort()
                return
            if rtype in blocked:
                await route.abort()
                return
            if block_scripts and rtype == "script":
                if not is_allowed(req_host):
                    await route.abort()
                    return
            await route.continue_()

        await self.page.route("**/*", handler)

    async def set_content(self, html: str) -> None:
        await self.page.set_content(html)

    async def close(self) -> None:
        with suppress(Exception):
            await self.page.close()
        if not self._shared_context:
            with suppress(Exception):
                await self.context.close()
