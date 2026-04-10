from __future__ import annotations

import contextlib
import logging
from typing import Any

from pydantic import BaseModel

from app.services.redis import get_redis

logger = logging.getLogger(__name__)

DOMAIN_STATE_TTL_SEC: int = 3600 * 24  # 24h
DOMAIN_STATE_KEY_PREFIX: str = "domain_state:"


class DomainState(BaseModel):
    proxy_used: bool = False
    headless_used: bool = True
    cdp_used: bool = False
    browser_state: dict[str, Any] | None = None  # Playwright storage_state
    proxy_session_id: str | None = None  # Sticky proxy session for IP reuse


class DomainStateService:
    """Load and save per-domain scraping state from Redis."""

    def load(self, *domains: str) -> dict[str, DomainState]:
        if not domains:
            return {}
        try:
            keys = [f"{DOMAIN_STATE_KEY_PREFIX}{d}" for d in domains]
            values = get_redis().mget(keys)
            result: dict[str, DomainState] = {}
            for domain, data in zip(domains, values, strict=False):
                if data:
                    result[domain] = DomainState.model_validate_json(data)
            return result
        except Exception:
            return {}

    def save(self, domain: str, state: DomainState) -> None:
        with contextlib.suppress(Exception):
            get_redis().setex(
                f"{DOMAIN_STATE_KEY_PREFIX}{domain}",
                DOMAIN_STATE_TTL_SEC,
                state.model_dump_json(),
            )


domain_state_service = DomainStateService()
