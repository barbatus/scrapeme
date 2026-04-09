from __future__ import annotations

import logging
from contextlib import suppress
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from playwright.async_api import StorageState

from .camoufox_browser import MAX_MEMORY_MB, CamoufoxBrowser, ProxyAuth
from .cdp_session import CDPBrowserPool

logger = logging.getLogger(__name__)

BrowserSession = CamoufoxBrowser | CDPBrowserPool

_camoufox: CamoufoxBrowser | None = None
_cdp_pool: CDPBrowserPool | None = None
_cdp_pool_failed: bool = False

_proxy_username: str = ""
_proxy_pwd: str = ""
_cdp_url: str = ""


def configure(
    *,
    proxy_username: str = "",
    proxy_pwd: str = "",
    cdp_url: str = "",
) -> None:
    global _proxy_username, _proxy_pwd, _cdp_url
    _proxy_username = proxy_username
    _proxy_pwd = proxy_pwd
    _cdp_url = cdp_url


def _ensure_configured() -> None:
    """Auto-configure from app.settings if available and not yet configured."""
    global _proxy_username, _proxy_pwd, _cdp_url
    if _proxy_username or _cdp_url:
        return
    try:
        from app.settings import settings

        _proxy_username = settings.proxy_username
        _proxy_pwd = settings.proxy_pwd
        _cdp_url = settings.cdp_url
    except ImportError:
        pass


def get_camoufox(
    use_headless: bool = False,
    block_images: bool = False,
    browser_state: StorageState | None = None,
    proxy_username: str | None = None,
    proxy_pwd: str | None = None,
) -> CamoufoxBrowser:
    """Get or create the camoufox browser singleton."""
    global _camoufox
    _ensure_configured()

    if _camoufox is not None:
        mem = _camoufox.memory_mb()
        if mem > MAX_MEMORY_MB:
            logger.warning(
                "camoufox.memory_restart rss=%.0fMB limit=%dMB", mem, MAX_MEMORY_MB
            )
            with suppress(Exception):
                _camoufox.close()
            _camoufox = None

    if _camoufox is not None:
        return _camoufox

    proxy_auth = (
        ProxyAuth(username=proxy_username, key=proxy_pwd)
        if proxy_username and proxy_pwd
        else None
    )
    _camoufox = CamoufoxBrowser(
        proxy_auth=proxy_auth,
        use_headless=use_headless,
        block_images=block_images,
        browser_state=browser_state,
    )
    return _camoufox


def get_cdp_pool(cdp_url: str) -> CDPBrowserPool | None:
    """Get or create the CDP browser pool singleton."""
    global _cdp_pool, _cdp_pool_failed

    if _cdp_pool is not None:
        return _cdp_pool
    if _cdp_pool_failed:
        return None

    if not _cdp_url:
        _cdp_pool_failed = True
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
