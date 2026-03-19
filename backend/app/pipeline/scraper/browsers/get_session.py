from __future__ import annotations

import logging
from contextlib import suppress

from hrequests import BrowserSession

from app.pipeline.scraper.consent_cookies import CONSENT_COOKIES
from app.settings import settings

from .camoufox_browser import ProxyAuth, get_camoufox_session

logger = logging.getLogger(__name__)

# Per-process cached browser session (safe in prefork — one task at a time).
_cached_session: BrowserSession | None = None
_cached_headless: bool = False


def _is_session_alive(session: BrowserSession) -> bool:
    try:
        session.evaluate("1")
        return True
    except Exception:
        return False


def get_session(
    use_proxy: bool = False,
    use_headless: bool = False,
) -> BrowserSession:
    """Get or reuse a cached Camoufox browser session."""
    global _cached_session, _cached_headless

    # Reuse cached session if alive and same headless mode.
    if _cached_session is not None and _cached_headless == use_headless:
        if _is_session_alive(_cached_session):
            logger.info("browser.session.reuse", extra={"proxy": use_proxy})
            return _cached_session
        else:
            logger.warning("browser.session.stale")
            _close_session(_cached_session)
            _cached_session = None

    close_cached_session()

    logger.info("browser.session.camoufox", extra={"proxy": use_proxy, "headless": use_headless})
    session = get_camoufox_session(
        proxy_auth=ProxyAuth(
            username=settings.proxy_username,
            key=settings.proxy_pwd,
        )
        if use_proxy and settings.proxy_username and settings.proxy_pwd
        else None,
        use_headless=use_headless,
    )
    session.inject_cookies(CONSENT_COOKIES)

    _cached_session = session
    _cached_headless = use_headless
    return session


def close_cached_session() -> None:
    """Close and discard any cached browser session."""
    global _cached_session
    if _cached_session is not None:
        _close_session(_cached_session)
        _cached_session = None


def _close_session(session: BrowserSession) -> None:
    with suppress(Exception):
        session.close()
