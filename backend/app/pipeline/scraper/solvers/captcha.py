"""Captcha solvers (reCAPTCHA v2, hCaptcha) via CapSolver."""

from __future__ import annotations

import logging
import re
import time
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.pipeline.scraper.helpers import PageSession

from .capsolver_client import solve_hcaptcha, solve_recaptcha_v2
from .detectors import detect_captcha

logger = logging.getLogger(__name__)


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


def _solve_captcha_challenge(page: PageSession, url: str) -> bool:
    """Solve a reCAPTCHA v2 or hCaptcha challenge using CapSolver."""
    sitekey = _extract_captcha_sitekey(page)
    captcha_type = detect_captcha(page)

    if not sitekey or not captcha_type:
        logger.warning(f"captcha.unknown type/sitekey for {url}")
        return False

    logger.info(f"captcha.solving {captcha_type} for {url}")

    if captcha_type in ("recaptcha_v2", "recaptcha_v2_enterprise"):
        enterprise = captcha_type == "recaptcha_v2_enterprise"
        solution = solve_recaptcha_v2(url, sitekey, enterprise=enterprise)
    elif captcha_type == "hcaptcha":
        solution = solve_hcaptcha(url, sitekey)
    else:
        logger.warning(f"captcha.unsupported type={captcha_type}")
        return False

    if solution and "gRecaptchaResponse" in solution:
        token = solution["gRecaptchaResponse"]
        try:
            page.evaluate(f"""
                const resp = document.querySelector('#g-recaptcha-response');
                if (resp) resp.value = '{token}';
                const hResp = document.querySelector('[name="h-captcha-response"]');
                if (hResp) hResp.value = '{token}';
                document.querySelector('form')?.submit();
            """)
        except Exception as e:
            logger.warning(f"captcha.submit_failed for {url}: {e}")
            return False
        time.sleep(3)
        logger.info(f"captcha.solved for {url}")
        return True

    return False


def solve_captcha(page: PageSession, url: str) -> bool:
    if not detect_captcha(page):
        return False
    return _solve_captcha_challenge(page, url)
