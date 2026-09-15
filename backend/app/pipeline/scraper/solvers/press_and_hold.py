"""PerimeterX press-and-hold bot challenge solver."""

from __future__ import annotations

import asyncio
import logging
import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ..helpers import PageSession

from .detectors import detect_bot, detect_press_and_hold

logger = logging.getLogger(__name__)

HOLD_SECONDS = 40
HOLD_ATTEMPTS = 2

_WIDGET = "#px-captcha"
_BUTTON_TEXT = re.compile(r"press\s*&\s*hold", re.IGNORECASE)


async def _wait_for_hold_target(page: PageSession) -> tuple[float, float] | None:
    """Page coordinates of the hold button, or of the widget when the button is not rendered yet."""

    async def hold_target(page: PageSession) -> tuple[float, float] | None:
        pw = page.page
        for frame in pw.frames:
            if frame is pw.main_frame:
                continue
            try:
                box = await frame.get_by_text(_BUTTON_TEXT).first.bounding_box(timeout=300)
            except Exception as e:  # detached / cross-origin frames are expected
                logger.debug(f"solvers.press_and_hold_frame_skipped error={type(e).__name__}")
                continue
            if box:
                return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
        try:
            box = await pw.locator(_WIDGET).bounding_box(timeout=2_000)
        except Exception:
            return None
        if not box:
            return None
        return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2

    for _ in range(15):
        target = await hold_target(page)
        if target:
            return target
        await asyncio.sleep(1)
    return None


async def _wall_gone(page: PageSession) -> bool:
    """A successful hold reloads the page a few seconds later; wait for the wall text itself to disappear.

    The widget vanishes a beat before the reload, so checking the widget alone reports success while
    the challenge page is still the current document.
    """
    for _ in range(15):
        try:
            if not await detect_bot(page):
                return True
        except Exception as e:
            logger.debug(f"solvers.press_and_hold_recheck_retry error={type(e).__name__}")
        await asyncio.sleep(1)
    return False


async def solve_press_and_hold(page: PageSession, *, domain: str) -> None:
    """Hold the challenge button with human-like jitter until the widget goes away."""
    if not await detect_press_and_hold(page):
        return
    logger.info(f"solvers.perimeterx_detected domain={domain}")

    try:
        for attempt in range(1, HOLD_ATTEMPTS + 1):
            if attempt > 1:
                # A rejected hold leaves the widget in an error state; a fresh page gets a fresh widget.
                await page.page.reload(wait_until="domcontentloaded")
            target = await _wait_for_hold_target(page)
            if not target:
                logger.warning(f"solvers.press_and_hold_button_not_ready domain={domain}")
                return
            await page.mouse_hold(*target, duration=HOLD_SECONDS)
            if await _wall_gone(page):
                logger.info(f"solvers.press_and_hold_solved domain={domain} attempt={attempt}")
                return
        logger.warning(f"solvers.press_and_hold_failed domain={domain} attempts={HOLD_ATTEMPTS}")
    except Exception:
        logger.warning(f"solvers.press_and_hold_error domain={domain}", exc_info=True)
