"""Captcha solvers (reCAPTCHA v2, hCaptcha) via CapSolver."""

from __future__ import annotations

import asyncio
import logging
import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.pipeline.scraper.helpers import PageSession

from .capsolver_client import async_solve
from .detectors import detect_captcha

logger = logging.getLogger(__name__)


async def _extract_captcha_sitekey(page: PageSession) -> str | None:
    """Extract captcha sitekey from page HTML."""
    html = await page.get_content()
    match = re.search(r'data-sitekey=["\']([a-zA-Z0-9_-]+)["\']', html)
    if match:
        return match.group(1)
    match = re.search(r'sitekey["\s:=]+["\']([a-zA-Z0-9_-]+)["\']', html)
    if match:
        return match.group(1)
    return None


async def _solve_captcha_challenge(page: PageSession, url: str) -> bool:
    """Solve a reCAPTCHA v2 or hCaptcha challenge using CapSolver."""
    sitekey = await _extract_captcha_sitekey(page)
    captcha_type = await detect_captcha(page)

    if not sitekey or not captcha_type:
        logger.warning(f"captcha.unknown type/sitekey for {url}")
        return False

    logger.info(f"captcha.solving {captcha_type} for {url}")

    if captcha_type in ("recaptcha_v2", "recaptcha_v2_enterprise"):
        task_type = (
            "ReCaptchaV2EnterpriseTaskProxyLess"
            if captcha_type == "recaptcha_v2_enterprise"
            else "ReCaptchaV2TaskProxyLess"
        )
        solution = await async_solve({"type": task_type, "websiteURL": url, "websiteKey": sitekey})
    elif captcha_type == "hcaptcha":
        solution = await async_solve({"type": "HCaptchaTaskProxyLess", "websiteURL": url, "websiteKey": sitekey})
    else:
        logger.warning(f"captcha.unsupported type={captcha_type}")
        return False

    if solution and "gRecaptchaResponse" in solution:
        token = solution["gRecaptchaResponse"]
        try:
            await page.evaluate(f"""
                const resp = document.querySelector('#g-recaptcha-response');
                if (resp) resp.value = '{token}';
                const hResp = document.querySelector('[name="h-captcha-response"]');
                if (hResp) hResp.value = '{token}';
                document.querySelector('form')?.submit();
            """)
        except Exception as e:
            logger.warning(f"captcha.submit_failed for {url}: {e}")
            return False
        await asyncio.sleep(3)
        logger.info(f"captcha.solved for {url}")
        return True

    return False


async def solve_captcha(page: PageSession, url: str) -> bool:
    if not await detect_captcha(page):
        return False
    return await _solve_captcha_challenge(page, url)
