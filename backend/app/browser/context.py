"""Browser contexts inside the worker's Foxbridge, one per browser session.

Each context has its own cookies, storage and cache. Clients reach it through a
context-scoped endpoint, /devtools/context/<browserContextId>, which Foxbridge
confines to that context. The unscoped browser endpoint is only used here, from
inside the worker. Every context gets its own identity (user agent, screen,
WebGL, fonts, noise seeds, timezone) as camoufox's AsyncNewContext would give it.
"""

from __future__ import annotations

import json
import logging
from typing import Any
from urllib.parse import unquote, urlsplit

from websockets.sync.client import connect

from app.services.foxbridge import FINGERPRINT_OS, FOXBRIDGE_PORT, get_foxbridge
from app.settings import settings

logger = logging.getLogger(__name__)


def _admin_call(method: str, params: dict[str, Any] | None = None, timeout: float = 30) -> dict[str, Any]:
    """Send one browser-level CDP command over the unscoped local endpoint."""
    get_foxbridge()
    with connect(
        f"ws://127.0.0.1:{FOXBRIDGE_PORT}/devtools/browser/foxbridge",
        additional_headers={"Authorization": f"Bearer {settings.foxbridge_token}"},
        open_timeout=timeout,
        max_size=None,
    ) as ws:
        ws.send(json.dumps({"id": 1, "method": method, "params": params or {}}))
        while True:
            msg = json.loads(ws.recv(timeout=timeout))
            if msg.get("id") == 1:
                if "error" in msg:
                    raise RuntimeError(f"CDP error on {method}: {msg['error']}")
                result: dict[str, Any] = msg.get("result", {})
                return result


# Playwright context option → Foxbridge createBrowserContext identity field.
_IDENTITY_FIELDS = {"user_agent": "userAgent", "locale": "locale", "timezone_id": "timezoneId"}


def context_identity(proxy_url: str | None) -> dict[str, Any]:
    """A fresh per-context fingerprint, as camoufox's AsyncNewContext makes one.

    With a proxy, the WebRTC IP and timezone follow the proxy's exit IP.
    """
    from camoufox.fingerprints import generate_context_fingerprint
    from camoufox.sync_api import _resolve_proxy_geo

    geo: dict[str, str | None] = {}
    if proxy_url:
        parts = urlsplit(proxy_url)
        geo = _resolve_proxy_geo({
            "server": f"{parts.scheme}://{parts.hostname}:{parts.port}",
            "username": unquote(parts.username or ""),
            "password": unquote(parts.password or ""),
        })
    fp = generate_context_fingerprint(os=FINGERPRINT_OS, webrtc_ip=geo.get("ip"))
    options = {**fp["context_options"]}
    if geo.get("timezone"):
        options["timezone_id"] = geo["timezone"]

    identity: dict[str, Any] = {"initScripts": [fp["init_script"]]}
    for key, value in options.items():
        if key in _IDENTITY_FIELDS:
            identity[_IDENTITY_FIELDS[key]] = value
        elif key == "viewport":
            identity["viewport"] = {**identity.get("viewport", {}), **value}
        elif key == "device_scale_factor":
            identity.setdefault("viewport", {})["deviceScaleFactor"] = value
        else:
            logger.warning(f"foxbridge.unsupported_context_option {key}")
    return identity


def create_context(url: str | None = None, proxy_url: str | None = None) -> str:
    """Create an isolated browser context with its own fingerprint and one tab.

    proxy_url ("http://user:pass@host:port") routes all of the context's
    traffic through that proxy.
    """
    params = context_identity(proxy_url)
    if proxy_url:
        params["proxyServer"] = proxy_url
    context_id: str = _admin_call("Target.createBrowserContext", params)["browserContextId"]
    _admin_call("Target.createTarget", {"url": url or "about:blank", "browserContextId": context_id})
    return context_id


def dispose_context(context_id: str) -> None:
    """Close the context's tabs and delete its cookies and storage."""
    _admin_call("Target.disposeBrowserContext", {"browserContextId": context_id})


def context_ws_path(context_id: str) -> str:
    """Path of the CDP endpoint confined to one context."""
    return f"/devtools/context/{context_id}"
