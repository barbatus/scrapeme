"""Type stubs for hrequests."""

from __future__ import annotations

from typing import Any

from hrequests.browser.browser import BrowserEngine as BrowserEngine
from hrequests.browser.browser import BrowserObjectWrapper as BrowserObjectWrapper
from hrequests.browser.browser import _Page
from hrequests.session import TLSSession as TLSSession

class Response:
    status_code: int
    headers: dict[str, str]
    text: str
    content: bytes
    url: str
    cookies: object
    raw: object
    def raise_for_status(self) -> None: ...

class BrowserElement:
    text: str
    attrs: dict[str, str]
    parent: BrowserElement | None
    def click(self) -> None: ...

class _Proxy:
    def to_playwright(self) -> dict[str, str] | None: ...

class BrowserSession:
    url: str
    content: str
    status_code: int | None
    page: _Page
    engine: BrowserEngine
    proxy: _Proxy | None
    verify: bool
    browser: str
    launch_options: dict[str, object]
    context: BrowserObjectWrapper | None
    client: object
    def __init__(
        self,
        *,
        engine: BrowserEngine = ...,
        session: object = ...,
        mock_human: bool = ...,
        headless: bool | str = ...,
        humanize: bool = ...,
        locale: list[str] | None = ...,
        enable_cache: bool = ...,
        block_images: bool = ...,
        proxy: object = ...,
        **kwargs: object,
    ) -> None: ...
    def goto(self, url: str, *, timeout: float = ..., wait_until: str = ..., **kwargs: object) -> object: ...
    def evaluate(self, script: str, **kwargs: object) -> Any: ...
    def find_all(self, selector: str, **kwargs: object) -> list[BrowserElement]: ...
    def mouse_hold(self, x: float, y: float, duration: float = ...) -> None: ...
    def inject_cookies(self, cookies: list[dict[str, object]]) -> None: ...
    def close(self) -> None: ...

def get(url: str, *, timeout: int = ..., **kwargs: object) -> Response: ...

class chrome:
    class Session(TLSSession):
        def __init__(self, timeout: int = ..., **kwargs: object) -> None: ...

class firefox:
    class Session(TLSSession):
        def __init__(self, timeout: int = ..., **kwargs: object) -> None: ...
        def get(self, url: str, **kwargs: object) -> Response: ...
        def post(self, url: str, **kwargs: object) -> Response: ...

class parser:
    class HTML:
        def __init__(self, *, session: object = ..., url: str = ..., html: str = ..., **kwargs: object) -> None: ...
        def find(self, selector: str, **kwargs: object) -> BrowserElement | None: ...
        def find_all(self, selector: str, **kwargs: object) -> list[BrowserElement]: ...
