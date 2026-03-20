"""Captcha solvers (reCAPTCHA v2, hCaptcha) via CapSolver."""

from __future__ import annotations

import logging
import re
import time
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.pipeline.scraper.helpers import PageSession

from .capsolver_client import solve_hcaptcha, solve_recaptcha_v2

logger = logging.getLogger(__name__)


def _detect_captcha_type(page: PageSession) -> str | None:
    """Detect reCAPTCHA v2 or hCaptcha on the page."""
    html = page.content.lower()
    if "recaptcha" in html or "g-recaptcha" in html:
        return "recaptcha_v2"
    if "hcaptcha" in html or "h-captcha" in html:
        return "hcaptcha"
    return None


def _extract_captcha_sitekey(page: PageSession) -> str | None:
    """Extract captcha sitekey from page HTML."""
    html = page.content
    match = re.search(r'data-sitekey=["\']([a-zA-Z0-9_-]+)["\']', html)
    if match:
        return match.group(1)
    match = re.search(r'sitekey["\s:=]+["\']([a-zA-Z0-9_-]+)["\']', html)
    if match:
        return match.group(1)
    return None


def solve_captcha(page: PageSession, url: str) -> bool:
    """Solve a reCAPTCHA v2 or hCaptcha challenge using CapSolver."""
    sitekey = _extract_captcha_sitekey(page)
    captcha_type = _detect_captcha_type(page)

    if not sitekey or not captcha_type:
        logger.warning(f"captcha.unknown type/sitekey for {url}")
        return False

    logger.info(f"captcha.solving {captcha_type} for {url}")

    if captcha_type == "recaptcha_v2":
        solution = solve_recaptcha_v2(url, sitekey)
    elif captcha_type == "hcaptcha":
        solution = solve_hcaptcha(url, sitekey)
    else:
        logger.warning(f"captcha.unsupported type={captcha_type}")
        return False

    if solution and "gRecaptchaResponse" in solution:
        token = solution["gRecaptchaResponse"]
        page.evaluate(f"""
            document.querySelector('#g-recaptcha-response').value = '{token}';
            document.querySelector('[name="h-captcha-response"]') &&
                (document.querySelector('[name="h-captcha-response"]').value = '{token}');
            document.querySelector('form')?.submit();
        """)
        time.sleep(3)
        logger.info(f"captcha.solved for {url}")
        return True

    return False
