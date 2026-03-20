"""Shared Redis client factory."""

from __future__ import annotations

from typing import Literal, overload

from redis import Redis

from app.settings import settings


@overload
def get_redis(*, decode_responses: Literal[True]) -> Redis[str]: ...


@overload
def get_redis(*, decode_responses: Literal[False] = ...) -> Redis[bytes]: ...


def get_redis(*, decode_responses: bool = False) -> Redis[str] | Redis[bytes]:
    if decode_responses:
        return Redis.from_url(settings.redis_url, decode_responses=True)
    return Redis.from_url(settings.redis_url, decode_responses=False)
