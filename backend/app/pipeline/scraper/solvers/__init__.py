"""Captcha and bot challenge solvers."""

from .captcha import solve_captcha
from .cloudflare import solve_cloudflare_challenge
from .datadome import solve_datadome_challenge
from .press_and_hold import solve_press_and_hold

__all__ = [
    "solve_captcha",
    "solve_cloudflare_challenge",
    "solve_datadome_challenge",
    "solve_press_and_hold",
]
