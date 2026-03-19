from __future__ import annotations

import asyncio
import platform
from contextlib import suppress
from threading import Event, Lock, Thread
from typing import TYPE_CHECKING, TypedDict
from urllib.parse import urlparse

if TYPE_CHECKING:
    from concurrent.futures import Future

    from playwright.async_api import Request as AsyncRequest
    from playwright.async_api import Route as AsyncRoute

import hrequests
from hrequests import BrowserSession
from hrequests.browser.engine import BrowserEngine, assert_browser
from hrequests.proxies import evomi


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
        """Kill the Playwright driver subprocess (upstream stop() is a no-op)."""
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


class CamoufoxSession(BrowserSession):
    """BrowserSession subclass that sets status_code after navigation."""

    _routes_installed: bool = False

    def inject_cookies(self, cookies: list[dict[str, str]]) -> None:
        """Inject cookies into the browser context."""
        pw_page = object.__getattribute__(self.page, "_obj")
        engine = object.__getattribute__(self.page, "_engine")
        engine.execute(lambda: pw_page.context.add_cookies(cookies))

    def goto(
        self,
        url: str,
        *,
        timeout: float = 180_000,
        wait_until: str = "domcontentloaded",
        **kwargs: object,
    ) -> object:
        self._install_blocking_routes(url)
        resp = self.page.goto(url, timeout=timeout, wait_until=wait_until)
        self.status_code = resp.status
        return resp

    def _install_blocking_routes(self, url: str) -> None:
        if self._routes_installed:
            return
        allowed_host = urlparse(url).hostname

        engine: _DaemonEngine = object.__getattribute__(self.page, "_engine")

        # Scripts from these hosts must run (anti-bot challenges, consent, etc.)
        allowed_script_hosts = {
            allowed_host,
            "captcha-delivery.com",
            "ct.captcha-delivery.com",
            "geo.captcha-delivery.com",
            "challenges.cloudflare.com",
            "www.google.com",
            "www.gstatic.com",
            "consent.google.com",
        }

        async def block_handler(route: AsyncRoute, request: AsyncRequest) -> None:
            rtype = request.resource_type
            if rtype in ("media", "font", "stylesheet"):
                await route.abort()
                return
            if rtype == "script":
                req_host = urlparse(request.url).hostname or ""
                if not any(req_host == h or req_host.endswith(f".{h}") for h in allowed_script_hosts):
                    await route.abort()
                    return
            await route.continue_()

        context = object.__getattribute__(self.page, "_obj").context
        engine.execute(lambda: context.route("**/*", block_handler))
        self._routes_installed = True

    def mouse_hold(self, x: float, y: float, duration: float = 10) -> None:
        """Move to (x, y), press mouse, hold for *duration* seconds, then release."""
        import time

        pw_page = self.page
        engine: _DaemonEngine = object.__getattribute__(pw_page, "_engine")
        mouse = object.__getattribute__(pw_page, "_obj").mouse

        async def _press() -> None:
            await mouse.move(x, y)
            await mouse.down()

        async def _release() -> None:
            await mouse.up()

        engine.execute(_press)
        time.sleep(duration)
        engine.execute(_release)


class ProxyAuth(TypedDict):
    username: str
    key: str


def get_camoufox_session(
    *,
    proxy_auth: ProxyAuth | None = None,
    use_headless: bool = False,
) -> CamoufoxSession:
    """Create a new Camoufox browser session with stealth settings."""

    engine = _DaemonEngine()
    session = hrequests.firefox.Session(timeout=30)
    headless: bool | str = use_headless
    if platform.system() == "Linux" and not use_headless:
        headless = "virtual"

    page = CamoufoxSession(
        engine=engine,
        session=session,
        mock_human=True,
        headless=headless,
        humanize=True,
        locale=["en-US"],
        enable_cache=True,
        block_images=True,
        proxy=evomi.ResidentialProxy(
            username=proxy_auth["username"],
            key=proxy_auth["key"],
        )
        if proxy_auth
        else None,
    )
    return page
