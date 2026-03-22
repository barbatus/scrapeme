"""PerimeterX press-and-hold / click-to-verify bot challenge solver."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.pipeline.scraper.helpers import PageSession

from .detectors import detect_press_and_hold

logger = logging.getLogger(__name__)


async def solve_press_and_hold(page: PageSession, *, domain: str) -> None:
    """Attempt to solve PerimeterX press-and-hold / click-to-verify bot challenges."""

    has_challenge = await detect_press_and_hold(page) or await page.find_all("#px-captcha")
    if not has_challenge:
        return
    logger.info(f"solvers.solving_press_and_hold domain={domain}")
    try:
        result = await page.evaluate("""
            (() => {
                const el = document.querySelector('#px-captcha');
                if (!el) return null;
                const rect = el.getBoundingClientRect();
                return {x: rect.left + rect.width / 2, y: rect.top + rect.height / 2};
            })()
        """)
        if not result or not isinstance(result, dict):
            return
        await page.mouse_hold(float(result["x"]), float(result["y"]), duration=10)
        logger.info(f"solvers.press_and_hold_completed domain={domain}")
    except Exception:
        logger.warning(f"solvers.press_and_hold_failed domain={domain}", exc_info=True)
