"""Foxbridge subprocess manager.

Foxbridge (our fork, in backend/foxbridge) is a Go binary that spawns Camoufox
over Juggler and exposes a CDP WebSocket. One Foxbridge runs per session worker.

Each browser session gets its own browser context (separate cookies, storage
and cache). Clients reach it through a context-scoped endpoint,
/devtools/context/<browserContextId>, which Foxbridge confines to that context.
The unscoped browser endpoint is only used here, from inside the worker.

Camoufox is configured as its own launcher does it, so sessions look like the
scraper's browsers: the browser-level fingerprint, fonts and addons come from
camoufox.utils.launch_options at start, and every context gets its own
identity (user agent, screen, WebGL, fonts, noise seeds, timezone) as
AsyncNewContext would give it. Like the scraper on Linux, Camoufox runs headed
on a virtual X display (Xvfb) rather than in headless mode.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import socket
import subprocess
import tempfile
import threading
import time
from contextlib import suppress
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

from browserforge.fingerprints import Screen
from websockets.sync.client import connect

from app.settings import settings

logger = logging.getLogger(__name__)


FOXBRIDGE_BIN = os.environ.get("FOXBRIDGE_BIN", "/usr/local/bin/foxbridge")
FOXBRIDGE_PORT = int(os.environ.get("FOXBRIDGE_PORT", "9222"))


FINGERPRINT_OS = "linux"


def _camoufox_launch_options(headless: bool) -> dict[str, Any]:
    """Browser-level settings, matching CamoufoxBrowser's launch options."""
    from camoufox.utils import launch_options

    options: dict[str, Any] = launch_options(
        os=FINGERPRINT_OS,
        headless=headless,
        humanize=2.0,
        locale=["en-US"],
        enable_cache=False,
        screen=Screen(min_width=1280, max_width=1920, min_height=800, max_height=1080),
        geoip=False,
        i_know_what_im_doing=True,
    )
    return options


def _write_profile(prefs: dict[str, Any]) -> str:
    """A fresh Firefox profile carrying the launcher's preferences."""
    profile = tempfile.mkdtemp(prefix="foxbridge-profile-")
    lines = [f"user_pref({json.dumps(k)}, {json.dumps(v)});" for k, v in prefs.items()]
    (Path(profile) / "user.js").write_text("\n".join(lines) + "\n")
    return profile


def _start_xvfb(xvfb: str) -> tuple[subprocess.Popen[bytes], str]:
    """Start a virtual X display on a free display number; return it and its DISPLAY."""
    read_fd, write_fd = os.pipe()
    proc = subprocess.Popen(  # noqa: S603 — fixed binary and flags
        [
            xvfb, "-displayfd", str(write_fd),
            "-screen", "0", "1920x1080x24",  # fits every fingerprint's screen
            "-nolisten", "tcp",
            # Without X shared memory Firefox sends frames over the socket. It is
            # not needed for correctness, and Rosetta (amd64 images on Apple
            # Silicon) crashes Firefox when it is on.
            "-extension", "MIT-SHM",
        ],
        pass_fds=(write_fd,),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    os.close(write_fd)
    with os.fdopen(read_fd) as f:
        display = f.readline().strip()  # Xvfb writes the number once it is ready
    if not display:
        proc.kill()
        raise RuntimeError("Xvfb did not start")
    return proc, f":{display}"


def _wait_for_port(port: int, timeout: float) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with suppress(OSError), socket.create_connection(("127.0.0.1", port), timeout=1):
            return
        time.sleep(0.5)
    raise RuntimeError(f"foxbridge did not open port {port} within {timeout}s")


class Foxbridge:
    """Wraps the foxbridge subprocess. One per worker process."""

    def __init__(self) -> None:
        self._proc: subprocess.Popen[bytes] | None = None
        self._xvfb: subprocess.Popen[bytes] | None = None
        self._display_env: dict[str, str] = {}

    def _ensure_display(self) -> bool:
        """Start Xvfb if wanted and possible; True when running headed on it."""
        xvfb = shutil.which("Xvfb")
        if not settings.browser_virtual_display or not xvfb:
            return False  # e.g. local runs on macOS
        if self._xvfb is None or self._xvfb.poll() is not None:
            self._xvfb, display = _start_xvfb(xvfb)
            self._display_env = {"DISPLAY": display}
            logger.info(f"foxbridge.xvfb_started display={display}")
        return True

    def start(self) -> None:
        headed = self._ensure_display()
        options = _camoufox_launch_options(headless=not headed)
        cmd = [
            FOXBRIDGE_BIN,
            "--binary", options["executable_path"],
            "--host", "0.0.0.0",  # noqa: S104 — reached by the gateway; token-protected
            "--port", str(FOXBRIDGE_PORT),
            "--backend", "juggler",
            "--profile", _write_profile(options.get("firefox_user_prefs") or {}),
        ]
        if options.get("headless"):
            cmd.append("--headless")
        cmd += options.get("args") or []  # handed through to Firefox
        logger.info(f"foxbridge.starting cmd={' '.join(cmd)}")
        self._proc = subprocess.Popen(  # noqa: S603 — fixed binary and flags
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            # Foxbridge passes its environment on to Camoufox, which reads its
            # fingerprint config from it. The token goes by env, not flag, so it
            # is not visible in `ps`.
            env={
                **os.environ,
                **options["env"],
                **(self._display_env if headed else {}),
                "FOXBRIDGE_TOKEN": settings.foxbridge_token,
            },
        )
        threading.Thread(target=self._drain_output, daemon=True).start()
        _wait_for_port(FOXBRIDGE_PORT, timeout=60)
        logger.info(f"foxbridge.ready port={FOXBRIDGE_PORT}")

    def _drain_output(self) -> None:
        proc = self._proc
        if not proc or not proc.stdout:
            return
        for line in iter(proc.stdout.readline, b""):
            decoded = line.decode("utf-8", errors="replace").rstrip()
            if decoded:
                logger.debug(f"foxbridge.stdout {decoded}")
        logger.warning("foxbridge.stdout_closed")

    @property
    def alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None


_instance: Foxbridge | None = None
_instance_lock = threading.Lock()


def get_foxbridge() -> Foxbridge:
    """Return the running Foxbridge, starting it if needed."""
    global _instance
    with _instance_lock:
        if _instance is None:
            _instance = Foxbridge()
        if not _instance.alive:
            _instance.start()  # a restart reuses the running Xvfb
        return _instance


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
