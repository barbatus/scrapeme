from __future__ import annotations

from typing import Protocol, runtime_checkable


@runtime_checkable
class Cache(Protocol):
    def get(self, key: str) -> str | None:
        """Return the cached value for *key*, or None if absent/expired."""
        ...

    def set(self, key: str, value: str, ttl_seconds: int) -> None:
        """Store *value* under *key* with a *ttl_seconds* expiry."""
        ...
