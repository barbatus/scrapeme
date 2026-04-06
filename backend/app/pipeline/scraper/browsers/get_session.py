from __future__ import annotations

import logging
from contextlib import suppress
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from playwright.async_api import StorageState

from app.settings import settings

from .camoufox_browser import MAX_MEMORY_MB, CamoufoxBrowser, ProxyAuth
from .cdp_session import CDPBrowserPool

logger = logging.getLogger(__name__)

BrowserSession = CamoufoxBrowser | CDPBrowserPool

_camoufox: CamoufoxBrowser | None = None
_cdp_pool: CDPBrowserPool | None = None
_cdp_pool_failed: bool = False


def get_camoufox(
    use_headless: bool = False,
    browser_state: StorageState | None = None,
) -> CamoufoxBrowser:
    """Get or create the camoufox browser singleton.

    Restarts the browser if its process tree exceeds MAX_MEMORY_MB.
    """
    global _camoufox

    if _camoufox is not None:
        mem = _camoufox.memory_mb()
        if mem > MAX_MEMORY_MB:
            logger.warning("camoufox.memory_restart rss=%.0fMB limit=%dMB", mem, MAX_MEMORY_MB)
            with suppress(Exception):
                _camoufox.close()
            _camoufox = None

    if _camoufox is not None:
        return _camoufox

    _camoufox = CamoufoxBrowser(
        proxy_auth=ProxyAuth(username=settings.proxy_username, key=settings.proxy_pwd),
        use_headless=use_headless,
        browser_state=browser_state,
    )
    return _camoufox


def get_cdp_pool() -> CDPBrowserPool | None:
    """Get or create the CDP browser pool singleton."""
    global _cdp_pool, _cdp_pool_failed
    if _cdp_pool is not None:
        return _cdp_pool
    if _cdp_pool_failed:
        return None

    try:
        _cdp_pool = CDPBrowserPool(endpoint_url=settings.cdp_url)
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
