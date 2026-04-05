"""Per-URL Redis cache for scrape results."""

from __future__ import annotations

import hashlib
import logging

from app.services.redis import get_redis

logger = logging.getLogger(__name__)

_CACHE_KEY_PREFIX = "scrape_cache:"
_CACHE_TTL_SEC = 60 * 60 * 24  # 24h


def _cache_key(url: str) -> str:
    return _CACHE_KEY_PREFIX + hashlib.sha256(url.encode()).hexdigest()[:32]


def get_cached_scrape(url: str) -> str | None:
    try:
        r = get_redis(decode_responses=True)
        raw = r.get(_cache_key(url))
        r.close()
        return raw if raw else None
    except Exception as e:
        logger.warning(f"scrape_cache.get_failed url={url} error={e}")
        return None


def set_cached_scrape(url: str, result_json: str) -> None:
    try:
        r = get_redis(decode_responses=True)
        r.setex(_cache_key(url), _CACHE_TTL_SEC, result_json)
        r.close()
    except Exception as e:
        logger.warning(f"scrape_cache.set_failed url={url} error={e}")
