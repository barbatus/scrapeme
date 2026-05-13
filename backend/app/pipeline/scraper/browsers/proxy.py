"""Proxy URL builder for residential proxy providers."""

from __future__ import annotations

from enum import StrEnum


class ProxyProvider(StrEnum):
    EVOMI = "evomi"


def from_url(provider: ProxyProvider, username: str, key: str) -> str:
    if provider == ProxyProvider.EVOMI:
        return f"http://{username}:{key}@core-residential.evomi.com:1000"
    raise ValueError(f"Unsupported proxy provider: {provider}")
