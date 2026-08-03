from __future__ import annotations

import logging
from contextlib import suppress
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from playwright.async_api import StorageState

from ..cache import Cache
from .camoufox_browser import URL_RECYCLE_THRESHOLD, CamoufoxBrowser, ProxyAuth
from .cdp_session import CDPBrowserPool

logger = logging.getLogger(__name__)

BrowserSession = CamoufoxBrowser | CDPBrowserPool

_camoufox: CamoufoxBrowser | None = None
_cdp_pool: CDPBrowserPool | None = None
_cdp_pool_failed: bool = False


def get_camoufox(
    use_headless: bool = False,
    block_images: bool = False,
    browser_state: StorageState | None = None,
    proxy_username: str | None = None,
    proxy_pwd: str | None = None,
    mobile_proxy_username: str | None = None,
    mobile_proxy_pwd: str | None = None,
    launch_overrides: dict[str, object] | None = None,
    cache: Cache | None = None,
) -> CamoufoxBrowser:
    """Get or create the camoufox browser singleton."""
    global _camoufox

    if _camoufox is not None and not _camoufox.check_alive():
        logger.warning("camoufox.dead_restart: browser disconnected, recreating singleton")
        with suppress(Exception):
            _camoufox.close()
        _camoufox = None

    if _camoufox is not None and _camoufox.scraped_url_count >= URL_RECYCLE_THRESHOLD:
        logger.warning(
            "camoufox.url_count_restart count=%d threshold=%d",
            _camoufox.scraped_url_count,
            URL_RECYCLE_THRESHOLD,
        )
        with suppress(Exception):
            _camoufox.close()
        _camoufox = None

    if _camoufox is not None:
        return _camoufox

    proxy_auth = ProxyAuth(username=proxy_username, key=proxy_pwd) if proxy_username and proxy_pwd else None
    mobile_proxy_auth = (
        ProxyAuth(username=mobile_proxy_username, key=mobile_proxy_pwd)
        if mobile_proxy_username and mobile_proxy_pwd
        else None
    )
    _camoufox = CamoufoxBrowser(
        proxy_auth=proxy_auth,
        mobile_proxy_auth=mobile_proxy_auth,
        use_headless=use_headless,
        block_images=block_images,
        browser_state=browser_state,
        launch_overrides=launch_overrides,
        cache=cache,
    )
    return _camoufox


def get_cdp_pool(cdp_url: str) -> CDPBrowserPool | None:
    """Get or create the CDP browser pool singleton."""
    global _cdp_pool, _cdp_pool_failed

    if _cdp_pool is not None:
        return _cdp_pool
    if _cdp_pool_failed:
        return None

    try:
        _cdp_pool = CDPBrowserPool(endpoint_url=cdp_url)
    except Exception as e:
        logger.warning(f"cdp_pool.unavailable: {e}")
        _cdp_pool_failed = True
        return None
    return _cdp_pool


def close_cached_browsers() -> None:
    global _camoufox, _cdp_pool, _cdp_pool_failed
    _cdp_pool_failed = False
    if _camoufox is not None:
        with suppress(Exception):
            _camoufox.close()
        _camoufox = None
    if _cdp_pool is not None:
        with suppress(Exception):
            _cdp_pool.close()
        _cdp_pool = None
