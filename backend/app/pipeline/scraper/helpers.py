"""Scrape statistics and common types."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.pipeline.scraper.browsers.page_session import BrowserPageSession as PageSession
    from app.pipeline.scraper.solvers import ChallengeResult

__all__ = ["PageSession", "ScrapeStats"]


@dataclass
class ScrapeStats:
    duration_sec: float = 0.0
    proxy_used: bool = False
    headless_used: bool = True
    cdp_used: bool = False
    attempts: int = 0
    traffic_bytes: int = 0
    challenges: list[ChallengeResult] = field(default_factory=list)
