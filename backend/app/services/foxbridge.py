"""Foxbridge subprocess manager.

Foxbridge (our fork, in backend/foxbridge) is a Go binary that spawns Camoufox
over Juggler and exposes a CDP WebSocket. One Foxbridge runs per session worker.

Camoufox is configured as its own launcher does it, so sessions look like the
scraper's browsers: the browser-level fingerprint, fonts and addons come from
camoufox.utils.launch_options at start. Like the scraper on Linux, Camoufox
runs headed on a virtual X display (Xvfb) rather than in headless mode.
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

from browserforge.fingerprints import Screen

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
            # Turns off X shared memory. Firefox crashes with it under Rosetta
            # (amd64 images on Apple Silicon); without it, frames go over the
            # X socket instead, with the same result.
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
        self.wait_for_port(timeout=60)
        logger.info(f"foxbridge.ready port={FOXBRIDGE_PORT}")

    def wait_for_port(self, timeout: float) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with suppress(OSError), socket.create_connection(("127.0.0.1", FOXBRIDGE_PORT), timeout=1):
                return
            time.sleep(0.5)
        raise RuntimeError(f"foxbridge did not open port {FOXBRIDGE_PORT} within {timeout}s")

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
