from __future__ import annotations

import asyncio
import logging
from typing import Any

import capsolver
from capsolver.capsolver import Capsolver

from .settings import get_capsolver_api_key

logger = logging.getLogger(__name__)


def solve(task: dict[str, Any]) -> dict[str, Any] | None:
    """Solve a captcha task via CapSolver. Returns the solution dict or None."""
    capsolver.api_key = get_capsolver_api_key()
    try:
        solution: dict[str, Any] = Capsolver.solve(task)
        logger.info("capsolver.solved")
        return solution
    except Exception as e:
        logger.warning(f"capsolver.error: {e}")
        return None


async def async_solve(task: dict[str, Any], timeout: float = 30) -> dict[str, Any] | None:
    try:
        return await asyncio.wait_for(
            asyncio.get_event_loop().run_in_executor(None, solve, task),
            timeout=timeout,
        )
    except TimeoutError:
        logger.warning(f"capsolver.timeout after {timeout}s")
        return None


def solve_recaptcha_v2(
    website_url: str,
    website_key: str,
    *,
    enterprise: bool = False,
) -> dict[str, Any] | None:
    task_type = "ReCaptchaV2EnterpriseTaskProxyLess" if enterprise else "ReCaptchaV2TaskProxyLess"
    return solve(
        {
            "type": task_type,
            "websiteURL": website_url,
            "websiteKey": website_key,
        }
    )


def solve_hcaptcha(website_url: str, website_key: str) -> dict[str, Any] | None:
    return solve(
        {
            "type": "HCaptchaTaskProxyLess",
            "websiteURL": website_url,
            "websiteKey": website_key,
        }
    )


def solve_perimeterx(website_url: str, px_app_id: str, proxy: str | None = None) -> dict[str, Any] | None:
    """Solve a PerimeterX / HUMAN challenge via CapSolver."""
    task: dict[str, Any] = {
        "websiteURL": website_url,
        "AppId": px_app_id,
    }
    if proxy:
        task["type"] = "AntiPerimeterXTask"
        task["proxy"] = proxy
    else:
        task["type"] = "AntiPerimeterXTaskProxyLess"
    return solve(task)
