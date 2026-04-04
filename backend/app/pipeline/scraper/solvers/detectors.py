"""Bot detection, captcha detection, and cookie consent handling."""

from __future__ import annotations

import asyncio
import logging
import re
from contextlib import suppress
from typing import TYPE_CHECKING

from markdownify import markdownify as md

if TYPE_CHECKING:
    from hrequests.parser import Element

    from app.pipeline.scraper.helpers import PageSession

logger = logging.getLogger(__name__)

ACCEPT_RE: re.Pattern[str] = re.compile(
    r"accept\s+all|accept\s+cookies|alle\s+akzeptieren|tout\s+accepter"
    r"|accepter\s+tout|aceptar\s+todo|agree\s+to\s+all|i\s+agree"
    r"|zaakceptuj\s+wszystko"  # Polish
    r"|aceitar\s+tudo"  # Portuguese
    r"|accetta\s+tutti"  # Italian
    r"|alles\s+accepteren"  # Dutch
    r"|acceptera\s+alla"  # Swedish
    r"|godta\s+alle"  # Norwegian
    r"|hyv.ksy\s+kaikki"  # Finnish
    r"|accepter\s+alle"  # Danish
    r"|p.ijmout\s+v.e",  # Czech
    re.I,
)

CHECK_BOT_RE: re.Pattern[str] = re.compile(
    (
        r"\b(?:access|bot)\b(?:\s+\S+){0,5}\s+\b(?:denied|blocked|detected)\b"
        r"|verification(\s+is\s+|\s+)required"
        r"|are\s+you\s+a\s+robot"
        r"|not\s+a\s+robot"
        r"|unusual\s+traffic"
        r"|just\s+a\s+moment"
        r"|verify\s+you\s+are\s+human"
        r"|pardon\s+our\s+interruption"
        r"|please\s+enable\s+javascript"
    ),
    re.I | re.DOTALL,
)


MIN_CONTENT_LENGTH = 1000


async def detect_bot(page: PageSession) -> re.Match[str] | None:
    """Check page content for common bot detection patterns.

    Bot/challenge pages are short — they contain only a warning message
    and no real content. If the page has substantial markdown (>1000 chars
    before the match), it's a real page with a <noscript> fallback, not a
    bot block.
    """
    html = await page.get_content()
    content = md(html)
    match = CHECK_BOT_RE.search(content)
    if match and match.start() > MIN_CONTENT_LENGTH:
        return None
    return match


async def detect_captcha(page: PageSession) -> str | None:
    """Detect reCAPTCHA v2 (standard or enterprise) or hCaptcha on the page."""
    html = (await page.get_content()).lower()
    if "recaptcha/enterprise" in html:
        return "recaptcha_v2_enterprise"
    if "recaptcha" in html or "g-recaptcha" in html:
        return "recaptcha_v2"
    if "hcaptcha" in html or "h-captcha" in html:
        return "hcaptcha"
    return None


async def detect_press_and_hold(page: PageSession) -> Element | None:
    """Check if the page has a press-and-hold / PerimeterX bot challenge."""
    px = await page.find_all("#px-captcha")
    if px:
        return px[0]
    # Check for iframe-based challenge
    for el in await page.find_all("iframe"):
        if "human verification challenge" in (el.attrs.get("title") or "").casefold():
            return el
    return None


async def accept_all_cookies(page: PageSession) -> None:
    """Find and click cookie consent buttons on the page."""
    buttons = await page.find_all("button, input, a")
    for el in buttons:
        txt = (el.text or el.attrs.get("value") or "").strip()
        if ACCEPT_RE.search(txt):
            url = str(await page.evaluate("window.location.href;"))
            with suppress(Exception):  # Click failed (element obscured, gone, etc.) — not critical
                await page.click(el.css_path, timeout=5000)
                await asyncio.sleep(1)
                logger.info("scrape_helpers.cookie_accepted", extra={"url": url})
            break
