from __future__ import annotations

from typing import Protocol, runtime_checkable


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
        handler: object,
    ) -> None: ...


from .camoufox_browser import CamoufoxBrowser, ProxyAuth
from .cdp_session import CDPBrowserPool
from .get_session import (
    BrowserSession,
    close_cached_browsers,
    configure,
    get_camoufox,
    get_cdp_pool,
)
from .page_session import BrowserPageSession

__all__ = [
    "BrowserPageSession",
    "BrowserSession",
    "CamoufoxBrowser",
    "CDPBrowserPool",
    "ProxyAuth",
    "close_cached_browsers",
    "configure",
    "get_camoufox",
    "get_cdp_pool",
]
