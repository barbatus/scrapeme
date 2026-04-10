"""PerimeterX press-and-hold / click-to-verify bot challenge solver."""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ..helpers import PageSession

from .detectors import detect_press_and_hold

logger = logging.getLogger(__name__)


async def solve_press_and_hold(page: PageSession, *, domain: str) -> None:
    """Solve PerimeterX challenge via press-and-hold with human-like mouse movement."""

    has_challenge = await detect_press_and_hold(page)
    if not has_challenge:
        return

    logger.info(f"solvers.perimeterx_detected domain={domain}")

    try:
        # Wait for the px-captcha button to actually render inside #px-captcha.
        coords = None
        for _ in range(15):
            coords = await page.evaluate("""() => {
                const el = document.querySelector('#px-captcha');
                if (!el || el.children.length === 0) return null;
                el.scrollIntoView({block: 'center'});
                const rect = el.getBoundingClientRect();
                if (rect.width === 0 || rect.height === 0) return null;
                return {x: rect.left + rect.width / 2, y: rect.top + rect.height / 2};
            }""")
            if coords and isinstance(coords, dict):
                break
            await asyncio.sleep(1)

        if not coords or not isinstance(coords, dict):
            logger.warning(f"solvers.press_and_hold_button_not_ready domain={domain}")
            return

        await page.mouse_hold(float(coords["x"]), float(coords["y"]), duration=12)
        await asyncio.sleep(3)

        if not await detect_press_and_hold(page):
            logger.info(f"solvers.press_and_hold_solved domain={domain}")
        else:
            logger.warning(f"solvers.press_and_hold_failed domain={domain}")
    except Exception:
        logger.warning(f"solvers.press_and_hold_error domain={domain}", exc_info=True)
