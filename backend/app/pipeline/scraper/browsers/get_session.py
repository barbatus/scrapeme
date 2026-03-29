from __future__ import annotations

import logging
from contextlib import suppress
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from playwright.async_api import StorageState

from app.settings import settings

from .camoufox_browser import CamoufoxBrowserPool, ProxyAuth
from .cdp_session import CDPBrowserPool

logger = logging.getLogger(__name__)

BrowserSession = CamoufoxBrowserPool | CDPBrowserPool

_camoufox_pool: CamoufoxBrowserPool | None = None
_cdp_pool: CDPBrowserPool | None = None


def get_camoufox(
    use_headless: bool = False,
    browser_state: StorageState | None = None,
) -> CamoufoxBrowserPool:
    """Get or create the camoufox browser pool singleton."""
    global _camoufox_pool
    if _camoufox_pool is not None:
        return _camoufox_pool

    _camoufox_pool = CamoufoxBrowserPool(
        proxy_auth=ProxyAuth(username=settings.proxy_username, key=settings.proxy_pwd),
        use_headless=use_headless,
        browser_state=browser_state,
    )
    return _camoufox_pool


def get_cdp_pool() -> CDPBrowserPool | None:
    """Get or create the CDP browser pool singleton."""
    global _cdp_pool
    if _cdp_pool is not None:
        return _cdp_pool

    try:
        _cdp_pool = CDPBrowserPool(endpoint_url=settings.cdp_url)
    except Exception:
        return None
    return _cdp_pool


def close_cached_browsers() -> None:
    global _camoufox_pool, _cdp_pool
    if _camoufox_pool is not None:
        with suppress(Exception):
            _camoufox_pool.close()
        _camoufox_pool = None
    if _cdp_pool is not None:
        with suppress(Exception):
            _cdp_pool.close()
        _cdp_pool = None
