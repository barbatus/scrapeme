"""Captcha and bot challenge solvers and detectors."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from ..models import ChallengeProvider, ChallengeStatus, ChallengeType
from .captcha import solve_captcha
from .cloudflare import is_cloudflare_challenge, solve_cloudflare_challenge
from .datadome import is_datadome_challenge, solve_datadome_challenge
from .detectors import accept_all_cookies, detect_bot, detect_captcha, detect_press_and_hold
from .press_and_hold import solve_press_and_hold

if TYPE_CHECKING:
    from ..helpers import PageSession

logger = logging.getLogger(__name__)


@dataclass
class ChallengeResult:
    challenge_type: ChallengeType
    status: ChallengeStatus
    provider: ChallengeProvider | None = None


_CAPTCHA_TYPE_TO_CHALLENGE: dict[str, ChallengeType] = {
    "recaptcha_v2": ChallengeType.RECAPTCHA_V2,
    "recaptcha_v2_enterprise": ChallengeType.RECAPTCHA_V2_ENTERPRISE,
    "hcaptcha": ChallengeType.HCAPTCHA,
}


async def _run_solver(
    challenge_type: ChallengeType,
    detect_fn: Callable[[], Awaitable[object]],
    solve_fn: Callable[[], Awaitable[None]],
    recheck_fn: Callable[[], Awaitable[object]] | None = None,
    provider: ChallengeProvider | None = None,
) -> ChallengeResult | None:
    if not await detect_fn():
        return None

    logger.info(f"challenge.detected type={challenge_type.value}")
    await solve_fn()

    if recheck_fn and await recheck_fn():
        logger.warning(f"challenge.failed type={challenge_type.value}")
        return ChallengeResult(challenge_type, ChallengeStatus.FAILED, provider=provider)

    logger.info(f"challenge.solved type={challenge_type.value}")
    return ChallengeResult(challenge_type, ChallengeStatus.SOLVED, provider=provider)


async def solve_challenges(
    page: PageSession,
    *,
    url: str,
    domain: str,
    proxy_password: str | None = None,
) -> list[ChallengeResult]:
    """Run all challenge solvers and return results for each detected challenge."""

    results: list[ChallengeResult] = []

    for challenge_type, detect_fn, solve_fn, recheck_fn, provider in [
        (
            ChallengeType.CLOUDFLARE,
            lambda: is_cloudflare_challenge(page),
            lambda: solve_cloudflare_challenge(page, domain=domain),
            lambda: is_cloudflare_challenge(page),
            ChallengeProvider.CAPSOLVER,
        ),
        (
            ChallengeType.DATADOME,
            lambda: is_datadome_challenge(page),
            lambda: solve_datadome_challenge(page, domain=domain, proxy_password=proxy_password),
            lambda: is_datadome_challenge(page),
            ChallengeProvider.TWOCAPTCHA,
        ),
        (
            ChallengeType.PRESS_AND_HOLD,
            lambda: detect_press_and_hold(page),
            lambda: solve_press_and_hold(page, domain=domain),
            lambda: detect_press_and_hold(page),
            None,
        ),
    ]:
        result = await _run_solver(challenge_type, detect_fn, solve_fn, recheck_fn, provider)
        if result:
            results.append(result)

    captcha_type = await detect_captcha(page)
    if captcha_type:
        challenge = _CAPTCHA_TYPE_TO_CHALLENGE.get(captcha_type, ChallengeType.RECAPTCHA_V2)
        solved = await solve_captcha(page, url)
        status = ChallengeStatus.SOLVED if solved else ChallengeStatus.FAILED
        results.append(ChallengeResult(challenge, status, provider=ChallengeProvider.CAPSOLVER))

    return results


__all__ = [
    "ChallengeResult",
    "ChallengeStatus",
    "ChallengeType",
    "accept_all_cookies",
    "detect_bot",
    "detect_captcha",
    "detect_press_and_hold",
    "is_datadome_challenge",
    "solve_captcha",
    "solve_challenges",
    "solve_cloudflare_challenge",
    "solve_datadome_challenge",
    "solve_press_and_hold",
]
