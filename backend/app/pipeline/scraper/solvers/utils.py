"""Shared constants and helpers for captcha/bot solvers."""

import uuid

from app.settings import settings

CHROME_WIN_UA: str = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def build_proxy_string() -> str | None:
    """Build a proxy string in host:port:user:pass format."""
    if not settings.proxy_username or not settings.proxy_pwd:
        return None
    return f"rp.evomi.com:1000:{settings.proxy_username}:{settings.proxy_pwd}"


def build_sticky_proxy() -> tuple[str, dict[str, str]] | None:
    """Build a sticky proxy session (same IP for solve + fetch).

    Returns (capsolver_format, playwright_proxy_dict) or None.
    """
    if not settings.proxy_username or not settings.proxy_pwd:
        return None
    session_id = uuid.uuid4().hex[:8]
    user = settings.proxy_username
    sticky_pwd = f"{settings.proxy_pwd}_session-{session_id}_lifetime-120"
    host = "rp.evomi.com"
    port = "1000"
    capsolver_fmt = f"{host}:{port}:{user}:{sticky_pwd}"
    playwright_proxy = {
        "server": f"http://{host}:{port}",
        "username": user,
        "password": sticky_pwd,
    }
    return capsolver_fmt, playwright_proxy
