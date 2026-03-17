"""Type stubs for hrequests.browser.engine."""

from __future__ import annotations

from collections.abc import Generator

from hrequests.browser.browser import BrowserEngine as BrowserEngine, BrowserObjectWrapper, _Page
from playwright.async_api import BrowserContext

def assert_browser(browser_type: str = ...) -> None: ...

class AbstractBrowserClient:
    engine: BrowserEngine
    context: BrowserObjectWrapper
    main_browser: object
    def __init__(self, *, engine: BrowserEngine, **kwargs: object) -> None: ...
    def __await__(self) -> Generator[object, None, AbstractBrowserClient]: ...
    def new_page(self) -> _Page: ...
    def stop(self) -> None: ...
    async def _start_context(self, **launch_args: object) -> BrowserContext: ...
