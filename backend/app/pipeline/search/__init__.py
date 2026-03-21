"""Search engine HTML parsers."""

from __future__ import annotations

from typing import Literal

from app.pipeline.agents.search import SearchResult

from .bing import extract_bing_results
from .google import extract_google_results


def parse_search_html(
    html: str,
    engine: Literal["google", "bing"],
) -> list[SearchResult]:
    """Parse search results from raw HTML using direct DOM parsing."""
    if engine == "google":
        return extract_google_results(html)
    return extract_bing_results(html)


__all__ = ["SearchResult", "parse_search_html"]
