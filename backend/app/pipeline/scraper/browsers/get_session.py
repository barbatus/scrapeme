from __future__ import annotations

import logging
from contextlib import suppress

from hrequests import BrowserSession

from app.pipeline.scraper.consent_cookies import CONSENT_COOKIES
from app.settings import settings

from .camoufox_browser import ProxyAuth, get_camoufox_session
from .cdp_session import CDPSession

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
    use_cdp: bool = False,
    browser_state: dict[str, object] | None = None,
    block_resources: bool = False,
) -> BrowserSession | CDPSession:
    """Get or reuse a cached Camoufox browser session, or a CDP session."""
    global _cached_session, _cached_headless

    if use_cdp and settings.cdp_url:
        close_cached_session()
        logger.info("browser.session.cdp")
        return CDPSession(endpoint_url=settings.cdp_url)

    # When browser_state is provided, always create a fresh session to apply it
    if browser_state:
        close_cached_session()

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

    proxy_auth = (
        ProxyAuth(username=settings.proxy_username, key=settings.proxy_pwd)
        if use_proxy and settings.proxy_username and settings.proxy_pwd
        else None
    )

    session = get_camoufox_session(
        proxy_auth=proxy_auth,
        use_headless=use_headless,
        browser_state=browser_state,
        block_resources=block_resources,
    )

    if not browser_state:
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
