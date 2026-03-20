from __future__ import annotations

from typing import TYPE_CHECKING
from urllib.parse import urlparse

from playwright.async_api import Request as AsyncRequest
from playwright.async_api import Route as AsyncRoute

if TYPE_CHECKING:
    from hrequests.browser.browser import BrowserObjectWrapper
    from playwright.async_api import BrowserContext

ALLOWED_SCRIPT_HOSTS: set[str] = {
    "captcha-delivery.com",
    "ct.captcha-delivery.com",
    "geo.captcha-delivery.com",
    "challenges.cloudflare.com",
    "www.google.com",
    "www.gstatic.com",
    "consent.google.com",
    "www.perimeterx.com",
    "client.perimeterx.net",
    "captcha.px-cdn.net",
}

BLOCKED_RESOURCE_TYPES: set[str] = {"media", "font", "stylesheet"}


class BlockingRoutesMixin:
    """Mixin that installs route-based resource blocking on a Playwright context."""

    _routes_installed: bool = False
    _allowed_script_host: str | None = None

    def _install_blocking_routes(
        self, context: BrowserContext | BrowserObjectWrapper | None, url: str | None = None
    ) -> None:
        if self._routes_installed:
            return

        if url:
            self._allowed_script_host = urlparse(url).hostname

        allowed_hosts = set(ALLOWED_SCRIPT_HOSTS)
        if self._allowed_script_host:
            allowed_hosts.add(self._allowed_script_host)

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

        if context is not None:
            context.route("**/*", block_handler)
        self._routes_installed = True
