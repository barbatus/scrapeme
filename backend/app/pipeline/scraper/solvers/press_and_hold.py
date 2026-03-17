"""PerimeterX press-and-hold / click-to-verify bot challenge solver."""

from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from hrequests import BrowserSession

logger = logging.getLogger(__name__)


def solve_press_and_hold(page: BrowserSession, *, domain: str) -> None:
    """Attempt to solve PerimeterX press-and-hold / click-to-verify bot challenges."""
    from app.pipeline.scraper.helpers import check_press_and_hold

    has_challenge = check_press_and_hold(page) or page.find_all("#px-captcha")
    if not has_challenge:
        return
    logger.info(f"solvers.solving_press_and_hold domain={domain}")
    try:
        coords = page.evaluate("""
            (() => {
                const el = document.querySelector('#px-captcha');
                if (!el) return null;
                const rect = el.getBoundingClientRect();
                return {x: rect.left + rect.width / 2, y: rect.top + rect.height / 2};
            })()
        """)
        if not coords:
            return
        page.mouse_hold(float(coords["x"]), float(coords["y"]), duration=10)
        time.sleep(3)
        logger.info(f"solvers.press_and_hold_completed domain={domain}")
    except Exception:
        logger.warning(f"solvers.press_and_hold_failed domain={domain}", exc_info=True)
