"""Bot detection, cookie consent handling, and scrape statistics."""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from hrequests import BrowserElement, BrowserSession

    from app.pipeline.scraper.browsers.cdp_session import CDPSession

    # Common type for any browser-like page object
    PageSession = BrowserSession | CDPSession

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
PRESS_AND_HOLD_RE: re.Pattern[str] = re.compile(r"Press & Hold", re.I)
CHECK_BOT_RE: re.Pattern[str] = re.compile(
    (
        r"\b(?:access|bot)\b(?:\s+\S+){0,5}\s+\b(?:denied|blocked|detected)\b"
        r"|verification(\s+is\s+|\s+)required"
        r"|are\s+you\s+a\s+robot"
        r"|just\s+a\s+moment"
        r"|verify\s+you\s+are\s+human"
        r"|pardon\s+our\s+interruption"
    ),
    re.I | re.DOTALL,
)
CHECK_CAPTCHA_RE: re.Pattern[str] = re.compile(r"captcha", re.I)


@dataclass
class ScrapeStats:
    duration_sec: float
    proxy_used: bool
    attempts: int
    headless_used: bool = True
    cdp_used: bool = False


def accept_all_cookies(page: PageSession, *, domain: str) -> None:
    """Find and click cookie consent buttons on the page."""
    buttons = page.find_all("button, input, a")
    logger.debug("scrape_helpers.accepting_cookies", extra={"domain": domain})
    for el in buttons:
        txt = (el.text or el.attrs.get("value") or "").strip()
        if ACCEPT_RE.search(txt):
            logger.info("scrape_helpers.cookie_accepted", extra={"domain": domain})
            el.click()
            time.sleep(3)
            break


def check_press_and_hold(page: PageSession) -> BrowserElement | None:
    """Check if the page has a press-and-hold bot challenge."""
    for el in page.find_all("iframe"):
        if "human verification challenge" in (el.attrs.get("title") or "").casefold():
            return el.parent
    return None


def check_bot_is_detected(page: PageSession) -> re.Match[str] | None:
    """Check page content for common bot detection patterns."""
    from markdownify import markdownify as md

    content = md(page.content)
    return CHECK_BOT_RE.search(content)


def check_captcha(page: PageSession) -> re.Match[str] | None:
    """Check page content for captcha challenges."""
    from markdownify import markdownify as md

    content = md(page.content)
    return CHECK_CAPTCHA_RE.search(content)
