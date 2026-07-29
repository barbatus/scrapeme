"""Proxy URL builder for residential proxy providers."""

from __future__ import annotations

from enum import StrEnum


class ProxyProvider(StrEnum):
    EVOMI = "evomi"


EVOMI_RESIDENTIAL_HOST = "core-residential.evomi.com:1000"
EVOMI_MOBILE_HOST = "mp.evomi.com:3000"


def from_url(provider: ProxyProvider, username: str, key: str, *, mobile: bool = False) -> str:
    if provider == ProxyProvider.EVOMI:
        host = EVOMI_MOBILE_HOST if mobile else EVOMI_RESIDENTIAL_HOST
        return f"http://{username}:{key}@{host}"
    raise ValueError(f"Unsupported proxy provider: {provider}")
