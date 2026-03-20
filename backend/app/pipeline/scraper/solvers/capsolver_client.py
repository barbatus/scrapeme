from __future__ import annotations

import logging
from typing import Any

import capsolver
from capsolver.capsolver import Capsolver

from app.settings import settings

logger = logging.getLogger(__name__)

capsolver.api_key = settings.capsolver_api_key


def solve(task: dict[str, Any]) -> dict[str, Any] | None:
    """Solve a captcha task via CapSolver. Returns the solution dict or None."""
    try:
        solution: dict[str, Any] = Capsolver.solve(task)
        logger.info("capsolver.solved")
        return solution
    except Exception as e:
        logger.warning(f"capsolver.error: {e}")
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
