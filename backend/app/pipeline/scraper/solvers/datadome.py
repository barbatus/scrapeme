"""DataDome anti-bot solver via 2Captcha."""

from __future__ import annotations

import asyncio
import logging
import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ..helpers import PageSession

from .settings import get_proxy_pwd, get_proxy_username
from .twocaptcha_client import async_solve_datadome

logger = logging.getLogger(__name__)

DATADOME_RE: re.Pattern[str] = re.compile(
    r'src="(https://geo\.captcha-delivery\.com/(?:captcha|interstitial)/\?[^"]+)"',
)


async def is_datadome_challenge(page: PageSession) -> bool:
    """Detect whether the current page is a DataDome challenge."""
    html = await page.get_content()
    return "captcha-delivery.com" in html and len(html) < 3000


async def _extract_captcha_url(page: PageSession) -> str | None:
    match = DATADOME_RE.search(await page.get_content())
    if match:
        return match.group(1).replace("&amp;", "&")
    return None


async def solve_datadome_challenge(page: PageSession, *, domain: str, proxy_password: str | None = None) -> None:
    """Detect and solve a DataDome challenge in the browser.

    1. Detect DataDome challenge on the camoufox page
    2. Extract captcha URL from the iframe
    3. Solve via 2Captcha with the browser's own Firefox UA
    4. Inject the returned datadome cookie into the browser
    5. Reload the page
    """
    if not await is_datadome_challenge(page):
        return

    captcha_url = await _extract_captcha_url(page)
    if not captcha_url:
        logger.warning(f"datadome_solver.no_captcha_url domain={domain}")
        return

    if "t=bv" in captcha_url:
        logger.warning(f"datadome_solver.ip_banned domain={domain}")
        return

    if not get_proxy_username() or not get_proxy_pwd():
        logger.warning(f"datadome_solver.no_proxy domain={domain}")
        return

    page_url = str(await page.evaluate("window.location.href") or f"https://{domain}")
    browser_ua = str(await page.evaluate("navigator.userAgent") or "")

    logger.info(f"datadome_solver.solving domain={domain}")

    result = await async_solve_datadome(
        captcha_url=captcha_url,
        page_url=page_url,
        user_agent=browser_ua,
        proxy_username=get_proxy_username(),
        proxy_password=proxy_password or get_proxy_pwd(),
    )

    if not result:
        logger.warning(f"datadome_solver.unsolved domain={domain}")
        return

    cookie_val = result.get("cookie") or result.get("code") or ""
    if not cookie_val:
        logger.warning(
            f"datadome_solver.no_cookie domain={domain} result_keys={sorted(result.keys())} result={str(result)[:200]}"
        )
        return

    # Parse cookie — could be "datadome=xxx; ..." or just a value
    if "=" in cookie_val:
        name_part = cookie_val.split(";")[0]
        cookie_name, _, cookie_value = name_part.partition("=")
    else:
        cookie_name = "datadome"
        cookie_value = cookie_val

    # Inject into camoufox session and reload
    await page.inject_cookies(
        [
            {
                "name": cookie_name.strip(),
                "value": cookie_value.strip(),
                "domain": f".{domain}",
                "path": "/",
            }
        ]
    )

    await page.goto(page_url, wait_until="domcontentloaded", timeout=60_000)
    await asyncio.sleep(3)
    logger.info(f"datadome_solver.solved domain={domain}")
