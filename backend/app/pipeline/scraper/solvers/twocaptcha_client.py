from __future__ import annotations

import logging
from typing import Any

from twocaptcha import TwoCaptcha

from app.settings import settings

logger = logging.getLogger(__name__)


def solve_datadome(
    *,
    captcha_url: str,
    page_url: str,
    user_agent: str,
    proxy_username: str,
    proxy_password: str,
) -> dict[str, Any] | None:
    """Solve a DataDome challenge via 2Captcha."""
    solver = TwoCaptcha(settings.captcha_token, defaultTimeout=120, pollingInterval=5)

    proxy = {
        "type": "HTTP",
        "uri": f"{proxy_username}:{proxy_password}@rp.evomi.com:1000",
    }

    try:
        result = solver.datadome(
            captcha_url=captcha_url,
            pageurl=page_url,
            userAgent=user_agent,
            proxy=proxy,
        )
        logger.info("twocaptcha.datadome_solved")
        return dict(result) if result else None
    except Exception as e:
        logger.warning(f"twocaptcha.datadome_error: {e}")
        return None


def solve_perimeterx(
    *,
    page_url: str,
    user_agent: str,
    proxy_username: str,
    proxy_password: str,
) -> dict[str, Any] | None:
    """Solve a PerimeterX / HUMAN challenge via 2Captcha."""
    if not settings.captcha_token:
        return None

    solver = TwoCaptcha(settings.captcha_token, defaultTimeout=30, pollingInterval=5)

    proxy = {
        "type": "HTTP",
        "uri": f"{proxy_username}:{proxy_password}@rp.evomi.com:1000",
    }

    try:
        result = solver.solve(
            type="PerimeterX",
            pageurl=page_url,
            userAgent=user_agent,
            proxy=proxy,
        )
        logger.info("twocaptcha.perimeterx_solved")
        return dict(result) if result else None
    except Exception as e:
        logger.warning(f"twocaptcha.perimeterx_error: {e}")
        return None
