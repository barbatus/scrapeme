"""Celery task: hold one isolated browser context until the session ends.

Each task occupies one thread in the sessions worker, so the queue spreads
sessions over browser pods and queue load drives scaling. The Foxbridge
subprocess (and its Camoufox child) is a per-worker singleton; every session
is a separate browser context inside it.
"""

from __future__ import annotations

import logging
import os
import secrets
import time
from urllib.parse import quote

import redis as sync_redis

from app.pipeline.scraper.browsers.camoufox_browser import sticky_proxy_password
from app.pipeline.scraper.browsers.proxy import EVOMI_RESIDENTIAL_HOST
from app.pipeline.worker import sessions_app
from app.services.foxbridge import FOXBRIDGE_PORT, context_ws_path, create_context, dispose_context
from app.services.session_registry import SESSION_IDLE_TIMEOUT, SESSION_TTL, session_key
from app.settings import settings

logger = logging.getLogger(__name__)

# Address the gateway uses to reach this worker's Foxbridge: the pod IP in
# Kubernetes (set from the downward API), the service name in docker-compose.
CDP_HOST = os.environ.get("CDP_SESSION_HOST") or os.environ.get("HOSTNAME", "localhost")


def _sticky_proxy_url(country: str | None = None) -> str | None:
    """Evomi residential proxy with a sticky IP for this session, as the scraper uses.

    country (ISO 3166 alpha-2, e.g. "PL") limits exit IPs to that country.
    """
    if not (settings.proxy_username and settings.proxy_pwd):
        return None
    base = f"{settings.proxy_pwd}_country-{country.upper()}" if country else settings.proxy_pwd
    password = sticky_proxy_password(base, secrets.token_hex(5).upper())
    return f"http://{quote(settings.proxy_username, safe='')}:{quote(password, safe='')}@{EVOMI_RESIDENTIAL_HOST}"


# No acks_late: if the worker dies the browser state is gone, and redelivery
# would hand the client a blank tab under the same session id.
@sessions_app.task(name="app.pipeline.browser_session_task.open_browser_session")
def open_browser_session(
    session_id: str,
    url: str | None = None,
    use_proxy: bool = True,
    proxy_country: str | None = None,
) -> None:
    """Create a browser context and hold it until closed or idle.

    The session ends when the API marks it closed, when the key disappears, or
    when no client has been connected for SESSION_IDLE_TIMEOUT seconds.
    """
    r = sync_redis.from_url(settings.redis_url, decode_responses=True)
    key = session_key(session_id)
    if not r.exists(key):
        return  # the API gave up waiting (or the client closed) before we started

    proxy_url = _sticky_proxy_url(proxy_country) if use_proxy else None
    if use_proxy and not proxy_url:
        logger.warning(f"browser_session.no_proxy_configured session={session_id}")
    context_id = create_context(url, proxy_url)
    try:
        r.hset(key, mapping={
            "cdp_ws": f"ws://{CDP_HOST}:{FOXBRIDGE_PORT}{context_ws_path(context_id)}",
            "status": "ready",
            "last_seen": time.time(),
        })
        logger.info(f"browser_session.ready session={session_id} context={context_id} proxy={bool(proxy_url)}")

        while True:
            status, last_seen = r.hmget(key, "status", "last_seen")
            if status != "ready":
                reason = "closed"
                break
            if time.time() - float(last_seen or 0) > SESSION_IDLE_TIMEOUT:
                reason = "idle"
                break
            r.expire(key, SESSION_TTL)
            time.sleep(1)
    finally:
        try:
            dispose_context(context_id)
        except Exception:
            logger.warning(f"browser_session.dispose_failed context={context_id}", exc_info=True)
        r.delete(key)
    logger.info(f"browser_session.closed session={session_id} reason={reason}")
