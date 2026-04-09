"""Cloudflare challenge solvers (Turnstile widget) via CapSolver."""

from __future__ import annotations

import asyncio
import logging
import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.pipeline.scraper.browsers.page_session import BrowserPageSession as PageSession

from .capsolver_client import async_solve

logger = logging.getLogger(__name__)

CF_CHALLENGE_RE: re.Pattern[str] = re.compile(
    r"Just a moment|Verify you are human|security verification|Pardon Our Interruption",
    re.I,
)


async def is_cloudflare_challenge(page: PageSession) -> bool:
    """Detect whether the current page is a Cloudflare challenge/interstitial."""
    html = await page.get_content()
    return bool(CF_CHALLENGE_RE.search(html[:3000]))


async def _extract_turnstile_site_key(page: PageSession) -> str | None:
    """Try to extract the Turnstile sitekey from the page DOM."""
    result = await page.evaluate("""
        (() => {
            const el = document.querySelector('[data-sitekey]');
            if (el) return el.getAttribute('data-sitekey');
            const iframes = document.querySelectorAll('iframe[src*="challenges.cloudflare.com"]');
            for (const iframe of iframes) {
                const match = iframe.src.match(/[?&]k=([^&]+)/);
                if (match) return match[1];
            }
            return null;
        })()
    """)
    if result:
        return str(result)
    html = await page.get_content()
    m = re.search(r'sitekey["\s:=]+["\']?(0x[0-9a-fA-F]{22,})', html)
    if m:
        return m.group(1)
    return None


async def _solve_turnstile_capsolver(site_key: str, page_url: str) -> str | None:
    """Solve a Cloudflare Turnstile widget via CapSolver (proxyless)."""
    solution = await async_solve(
        {
            "type": "AntiTurnstileTaskProxyLess",
            "websiteURL": page_url,
            "websiteKey": site_key,
        }
    )
    if solution:
        return solution.get("token")
    return None


async def solve_cloudflare_challenge(page: PageSession, *, domain: str) -> None:
    """Detect and solve a Cloudflare challenge on the current page.

    Handles embedded Turnstile widgets (sitekey in DOM) via CapSolver.
    """
    if not await is_cloudflare_challenge(page):
        return

    logger.info(f"cloudflare_solver.detected domain={domain}")

    url = str(await page.evaluate("window.location.href") or f"https://{domain}")

    site_key = await _extract_turnstile_site_key(page)
    if site_key:
        logger.info(f"cloudflare_solver.dom_sitekey={site_key[:16]}... domain={domain}")
        token = await _solve_turnstile_capsolver(site_key, url)
        if token:
            await _inject_turnstile_token(page, token)
            logger.info(f"cloudflare_solver.turnstile_injected domain={domain}")
            return

    logger.warning(f"cloudflare_solver.challenge_unsolved domain={domain}")


async def _inject_turnstile_token(page: PageSession, token: str) -> None:
    """Inject a solved Turnstile token into the page and submit."""
    await page.evaluate(f"""
        (() => {{
            const input = document.querySelector('input[name="cf-turnstile-response"]');
            if (input) input.value = "{token}";

            const widget = document.querySelector('[data-callback]');
            if (widget) {{
                const cbName = widget.getAttribute('data-callback');
                if (window[cbName]) window[cbName]('{token}');
            }}

            const form = document.querySelector('form');
            if (form) form.submit();
        }})()
    """)
    await asyncio.sleep(5)
