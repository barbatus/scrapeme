"""Scrape statistics and common types."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from hrequests import BrowserSession

    from app.pipeline.scraper.browsers.cdp_session import CDPSession
    from app.pipeline.scraper.solvers import ChallengeResult

    # Common type for any browser-like page object
    PageSession = BrowserSession | CDPSession


@dataclass
class ScrapeStats:
    duration_sec: float
    proxy_used: bool
    attempts: int
    headless_used: bool = True
    cdp_used: bool = False
    challenges: list[ChallengeResult] = field(default_factory=list)
