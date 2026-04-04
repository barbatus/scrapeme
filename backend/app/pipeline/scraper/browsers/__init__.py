from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, runtime_checkable
from urllib.parse import urlparse

from playwright.async_api import Request as AsyncRequest
from playwright.async_api import Route as AsyncRoute

if TYPE_CHECKING:
    from collections.abc import Callable, Coroutine

    from playwright.async_api import BrowserContext as AsyncBrowserContext

ALLOWED_SCRIPT_HOSTS: set[str] = {
    "captcha-delivery.com",
    "cloudflare.com",
    "google.com",
    "gstatic.com",
    "bing.com",
    "perimeterx.com",
    "perimeterx.net",
    "px-cdn.net",
}

BLOCKED_RESOURCE_TYPES: set[str] = {"media", "font", "stylesheet", "image"}


@runtime_checkable
class WrappedPage(Protocol):
    """Protocol for a sync-wrapped Playwright page (BrowserObjectWrapper around Page)."""

    @property
    def url(self) -> str: ...
    def goto(self, url: str, **kwargs: object) -> object: ...
    def content(self) -> str: ...
    def evaluate(self, expression: str, arg: object = None) -> object: ...
    def click(self, selector: str, **kwargs: object) -> None: ...
    def close(self) -> None: ...


@runtime_checkable
class WrappedContext(Protocol):
    """Protocol for a sync-wrapped Playwright browser context."""

    def new_page(self) -> WrappedPage: ...
    def add_cookies(self, cookies: object) -> None: ...
    def route(
        self,
        url: str,
        handler: Callable[[AsyncRoute, AsyncRequest], Coroutine[object, object, None]],
    ) -> None: ...


def _make_block_handler(
    allowed_hosts: set[str],
) -> Callable[[AsyncRoute, AsyncRequest], Coroutine[object, object, None]]:
    async def block_handler(route: AsyncRoute, request: AsyncRequest) -> None:
        rtype = request.resource_type
        if rtype in BLOCKED_RESOURCE_TYPES:
            await route.abort()
            return
        if rtype == "script":
            req_host = urlparse(request.url).hostname or ""
            if not any(req_host == h or req_host.endswith(f".{h}") for h in allowed_hosts):
                await route.abort()
                return
        await route.continue_()

    return block_handler


class BlockingRoutesMixin:
    """Mixin that installs route-based resource blocking on a Playwright context."""

    _routes_installed: bool = False
    _allowed_script_host: str | None = None

    async def _async_install_blocking_routes(self, context: AsyncBrowserContext, url: str | None = None) -> None:
        if url:
            self._allowed_script_host = urlparse(url).hostname

        allowed_hosts = set(ALLOWED_SCRIPT_HOSTS)
        if self._allowed_script_host:
            allowed_hosts.add(self._allowed_script_host)

        if context is not None:
            await context.route("**/*", _make_block_handler(allowed_hosts))
