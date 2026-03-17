"""Cloudflare challenge solvers (Turnstile, JS Challenge) via CapSolver."""

from __future__ import annotations

import logging
import re
import time
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from hrequests import BrowserSession

from app.settings import settings

from .capsolver_client import create_and_poll

logger = logging.getLogger(__name__)

_CF_CHALLENGE_RE: re.Pattern[str] = re.compile(
    r"Just a moment|Verify you are human|security verification|Pardon Our Interruption",
    re.I,
)

_CHROME_WIN_UA: str = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def _is_cloudflare_challenge(page: BrowserSession) -> bool:
    """Detect whether the current page is a Cloudflare challenge/interstitial."""
    html = page.content
    return bool(_CF_CHALLENGE_RE.search(html[:3000]))


def _extract_turnstile_site_key(page: BrowserSession) -> str | None:
    """Try to extract the Turnstile sitekey from the page."""
    result = page.evaluate("""
        (() => {
            const el = document.querySelector('[data-sitekey]');
            if (el) return el.getAttribute('data-sitekey');
            const iframe = document.querySelector('iframe[src*="challenges.cloudflare.com"]');
            if (iframe) {
                const match = iframe.src.match(/[?&]k=([^&]+)/);
                if (match) return match[1];
            }
            return null;
        })()
    """)
    return str(result) if result else None


def _solve_turnstile(site_key: str, page_url: str) -> str | None:
    """Solve a Cloudflare Turnstile widget via CapSolver."""
    solution = create_and_poll(
        {
            "type": "AntiTurnstileTaskProxyLess",
            "websiteURL": page_url,
            "websiteKey": site_key,
        }
    )
    if solution:
        return solution.get("token")
    return None


def _build_proxy_string() -> str | None:
    if not settings.proxy_username or not settings.proxy_pwd:
        return None
    return f"rp.evomi.com:1000:{settings.proxy_username}:{settings.proxy_pwd}"


def _solve_js_challenge(page_url: str, html: str, user_agent: str) -> dict[str, Any] | None:
    """Solve a Cloudflare JS Challenge (interstitial) via CapSolver."""
    proxy = _build_proxy_string()
    if not proxy:
        logger.warning("cloudflare_solver.no_proxy_for_challenge")
        return None
    return create_and_poll(
        {
            "type": "AntiCloudflareTask",
            "websiteURL": page_url,
            "html": html[:50_000],
            "proxy": proxy,
            "userAgent": _CHROME_WIN_UA,
        }
    )


def solve_cloudflare_challenge(page: BrowserSession, *, domain: str) -> None:
    """Detect and solve a Cloudflare challenge on the current page.

    Tries Turnstile first (widget with sitekey), then falls back to
    the AntiCloudflare challenge solver (JS interstitial).
    """
    if not _is_cloudflare_challenge(page):
        return

    logger.info(f"cloudflare_solver.detected domain={domain}")

    url: str = page.evaluate("window.location.href") or f"https://{domain}"
    site_key = _extract_turnstile_site_key(page)

    if site_key:
        token = _solve_turnstile(site_key, url)
        if not token:
            return

        page.evaluate(f"""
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
        time.sleep(5)
        logger.info(f"cloudflare_solver.turnstile_injected domain={domain}")
        return

    # No sitekey — try the JS challenge solver
    html = page.content
    user_agent: str = page.evaluate("navigator.userAgent") or ""
    solution = _solve_js_challenge(url, html, user_agent)
    if not solution:
        logger.warning(f"cloudflare_solver.challenge_unsolved domain={domain}")
        return

    # Inject cf_clearance cookie and reload
    cf_clearance = (solution.get("cookies") or {}).get("cf_clearance")
    if cf_clearance:
        page.evaluate(f'document.cookie = "cf_clearance={cf_clearance}; path=/; domain=.{domain}";')
        page.goto(url, wait_until="domcontentloaded")
        time.sleep(3)
        logger.info(f"cloudflare_solver.challenge_solved domain={domain}")
    else:
        logger.warning(f"cloudflare_solver.no_clearance_cookie domain={domain}")
