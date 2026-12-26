"""Celery task: hold one isolated browser context until the session ends.

Each task occupies one thread in the sessions worker, so the queue spreads
sessions over browser pods and queue load drives scaling. The Foxbridge
subprocess (and its Camoufox child) is a per-worker singleton; every session
is a separate browser context inside it.
"""

from __future__ import annotations

import logging
import os
import time

import redis as sync_redis

from app.browser.context import context_ws_path, create_context, dispose_context
from app.browser.proxy import sticky_proxy_url
from app.pipeline.worker import sessions_app
from app.services.foxbridge import FOXBRIDGE_PORT
from app.services.session_registry import SESSION_IDLE_TIMEOUT, SESSION_TTL, session_key
from app.settings import settings

logger = logging.getLogger(__name__)

# Address the gateway uses to reach this worker's Foxbridge: the pod IP in
# Kubernetes (set from the downward API), the service name in docker-compose.
CDP_HOST = os.environ.get("CDP_SESSION_HOST") or os.environ.get("HOSTNAME", "localhost")


# Acknowledged at the start, unlike other tasks: if the worker dies the browser
# state is gone, and redelivery would hand the client a blank tab under the same
# session id. Also, RabbitMQ closes the channel of a consumer that holds a
# message for 30 minutes, and the worker then takes no new sessions.
@sessions_app.task(name="app.browser.browser_session_task.open_browser_session", acks_late=False)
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

    proxy_url = sticky_proxy_url(proxy_country) if use_proxy else None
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
