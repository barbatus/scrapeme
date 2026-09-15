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

    from ..helpers import PageSession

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
        # English
        r"\b(?:access|bot)\b(?:\s+\S+){0,5}\s+\b(?:denied|blocked|detected)\b"
        r"|verification(\s+is\s+|\s+)required"
        r"|are\s+you\s+a\s+robot"
        r"|not\s+a\s+robot"
        r"|unusual\s+traffic"
        r"|unusual\s+activity"
        r"|just\s+a\s+moment"
        r"|verify\s+you\s+are\s+human"
        r"|pardon\s+our\s+interruption"
        r"|press\s+(?:and|&)\s+hold"
        r"|something\s+went\s+wrong\s+while\s+loading"
        # Spanish
        r"|tráfico\s+inusual"
        r"|actividad\s+inusual"
        r"|pulsar\s+y\s+mantener"
        r"|eres\s+un\s+robot"
        # Portuguese
        r"|tráfego\s+(?:incomum|invulgar)"
        r"|atividade\s+(?:incomum|invulgar)"
        # French
        r"|trafic\s+inhabituel"
        r"|activité\s+inhabituelle"
        r"|appuyez\s+et\s+maintenez"
        # German
        r"|ungewöhnlich(?:er|en)\s+(?:zugriff|datenverkehr|aktivität)"
        r"|drücken\s+und\s+halten"
        # Italian
        r"|traffico\s+insolito"
        r"|premi\s+e\s+tieni"
    ),
    re.I | re.DOTALL,
)


MIN_CONTENT_LENGTH = 1000


_WALL_URL_MARKERS = ("consent.", "/collectConsent", "guce.", "/copyConsent")


async def detect_bot(page: PageSession) -> str | re.Match[str] | None:
    """Check the page for bot detection / consent wall signals.

    Returns a truthy marker (URL substring or regex match) if the page is
    a wall, otherwise None. Two checks:

    1. URL pattern — if we got redirected to a known consent / login /
       paywall subdomain, treat it as bot detection so the retry state
       machine escalates to proxy.
    2. Content pattern — short bot/challenge pages whose markdown matches
       CHECK_BOT_RE within the first MIN_CONTENT_LENGTH chars.
    """
    current_url = page.get_url()
    for m in _WALL_URL_MARKERS:
        if m in current_url:
            return m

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
    """Check if the page shows a press-and-hold / PerimeterX bot challenge."""
    px = await page.find_all("#px-captcha")
    if px:
        try:
            box = await page.page.locator("#px-captcha").first.bounding_box(timeout=1_000)
        except Exception:
            box = None
        if box and box["height"] > 0:
            return px[0]
        return None
    # Check for iframe-based challenge by URL (language-independent)
    # then fall back to title in known languages.
    for el in await page.find_all("iframe"):
        src = el.attrs.get("src", "").lower()
        if "captcha.px-cdn.net" in src or "/_px/captcha" in src:
            return el
        title = (el.attrs.get("title") or "").casefold()
        if (
            "human verification challenge" in title  # en
            or "verificación humana" in title  # es
            or "verificação humana" in title  # pt
            or "vérification humaine" in title  # fr
            or "menschliche überprüfung" in title  # de
        ):
            return el
    return None


async def accept_all_cookies(page: PageSession) -> bool:
    """Find and click cookie consent / accept-all buttons on the page."""
    buttons = await page.find_all("button, input[type=submit], input, a")
    for el in buttons:
        txt = (el.text or el.attrs.get("value") or "").strip()
        if ACCEPT_RE.search(txt):
            with suppress(Exception):
                await page.click(el.css_path, timeout=5000)
                await asyncio.sleep(3)
                logger.info("scrape.cookie_accepted", extra={"url": page.get_url()})
                return True
    return False
