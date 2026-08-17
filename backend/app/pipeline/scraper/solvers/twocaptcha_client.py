from __future__ import annotations

import asyncio
import functools
import logging
from typing import Any

from twocaptcha import TwoCaptcha

from .settings import get_captcha_token

logger = logging.getLogger(__name__)


def solve_datadome(
    *,
    captcha_url: str,
    page_url: str,
    user_agent: str,
    proxy_uri: str,
) -> dict[str, Any] | None:
    """Solve a DataDome challenge via 2Captcha.

    ``proxy_uri`` (user:pass@host:port) should be the same proxy the browser used to load the
    challenge — DataDome solutions are IP-bound.
    """
    solver = TwoCaptcha(get_captcha_token(), defaultTimeout=120, pollingInterval=5)

    proxy = {"type": "HTTP", "uri": proxy_uri}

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


async def async_solve_datadome(timeout: float = 130, **kwargs: Any) -> dict[str, Any] | None:
    try:
        return await asyncio.wait_for(
            asyncio.get_event_loop().run_in_executor(None, functools.partial(solve_datadome, **kwargs)),
            timeout=timeout,
        )
    except TimeoutError:
        logger.warning(f"twocaptcha.datadome_timeout after {timeout}s")
        return None
