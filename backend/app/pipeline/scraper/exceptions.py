from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.pipeline.scraper.helpers import ScrapeStats
    from app.pipeline.scraper.scrapers import ScraperConfig


class ScraperException(Exception):
    def __init__(self, msg: str | None = None) -> None:
        super().__init__(msg)
        self.msg = msg or ""

    def __str__(self) -> str:
        return self.msg


class BotDetectedException(ScraperException):
    def __init__(
        self,
        url: str,
        reason: str,
        stats: ScrapeStats | None = None,
        *,
        config: ScraperConfig,
    ) -> None:
        super().__init__(f"Bot detected on {url}: {reason}")
        self.stats = stats
        self.config = config


class CaptchaSolveException(ScraperException):
    def __init__(self, url: str, reason: str) -> None:
        super().__init__(f"Captcha solve failed on {url}: {reason}")
