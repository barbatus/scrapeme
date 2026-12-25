"""Proxy URLs for browser sessions, built from the scraper's Evomi settings."""

from __future__ import annotations

import secrets
from urllib.parse import quote

from app.pipeline.scraper.browsers.camoufox_browser import sticky_proxy_password
from app.pipeline.scraper.browsers.proxy import EVOMI_RESIDENTIAL_HOST
from app.settings import settings


def sticky_proxy_url(country: str | None = None) -> str | None:
    """Evomi residential proxy with a sticky IP for this session, as the scraper uses.

    country (ISO 3166 alpha-2, e.g. "PL") limits exit IPs to that country.
    """
    if not (settings.proxy_username and settings.proxy_pwd):
        return None
    base = f"{settings.proxy_pwd}_country-{country.upper()}" if country else settings.proxy_pwd
    password = sticky_proxy_password(base, secrets.token_hex(5).upper())
    return f"http://{quote(settings.proxy_username, safe='')}:{quote(password, safe='')}@{EVOMI_RESIDENTIAL_HOST}"
