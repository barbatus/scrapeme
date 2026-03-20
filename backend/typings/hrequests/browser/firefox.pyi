"""Type stubs for hrequests.browser.firefox."""

from __future__ import annotations

from typing import Any

from playwright.async_api import BrowserContext

from .engine import AbstractBrowserClient


class FirefoxBrowserClient(AbstractBrowserClient):
    proxy: dict[str, str] | None
    verify: bool
    async def _start_context(self, **launch_args: Any) -> BrowserContext: ...
