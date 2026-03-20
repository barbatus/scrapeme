"""LLM-based search results parser."""

from __future__ import annotations

import logging
import re
from time import monotonic
from urllib.parse import unquote

from pydantic import BaseModel, Field
from pydantic_ai import Agent
from pydantic_ai.models.fallback import FallbackModel

from app.metrics import observe_llm_request
from app.pipeline.agents.prompts.renderer import render_prompt
from app.pipeline.llm import _build_model

logger = logging.getLogger(__name__)

SEARCH_PARSER_MODEL = "openai/gpt-4.1-nano"
SEARCH_PARSER_FALLBACK = "openai/gpt-4.1-mini"

# Google redirect pattern: /url?q=https://example.com/...&sa=...
_GOOGLE_REDIRECT_RE = re.compile(r"^/url\?.*?q=(https?://[^&]+)")
# Double-prefixed: https://example.com/https://example.com/path
_DOUBLE_PREFIX_RE = re.compile(r"^(https?://[^/]+/)https?://")


class SearchResult(BaseModel):
    title: str
    url: str
    description: str | None = None


class SearchResults(BaseModel):
    results: list[SearchResult] = Field(description="Organic search results in order")


def _sanitize_url(url: str) -> str:
    url = url.strip()
    m = _GOOGLE_REDIRECT_RE.match(url)
    if m:
        url = unquote(m.group(1))
    m = _DOUBLE_PREFIX_RE.match(url)
    if m:
        url = url[len(m.group(1)) :]
    return url


def sanitize_search_results(results: SearchResults) -> list[SearchResult]:
    sanitized = []
    for r in results.results:
        clean_url = _sanitize_url(r.url)
        if clean_url.startswith("http"):
            sanitized.append(SearchResult(title=r.title, url=clean_url, description=r.description))
    return sanitized


async def parse_search_results(
    markdown: str,
    models: list[str] | None = None,
) -> list[SearchResult]:
    """Parse search engine results page markdown into structured results."""
    model_ids = models or [SEARCH_PARSER_MODEL, SEARCH_PARSER_FALLBACK]
    built = [_build_model(m) for m in model_ids]

    system_prompt = render_prompt("search_parser.j2")
    user_message = f"Parse the search results from this page:\n\n{markdown}"

    agent: Agent[None, SearchResults] = Agent(
        FallbackModel(*built),
        system_prompt=system_prompt,
        output_type=SearchResults,
    )

    start = monotonic()
    success = True
    try:
        result = await agent.run(user_message)
        output = sanitize_search_results(result.output)
    except Exception:
        success = False
        observe_llm_request(SEARCH_PARSER_MODEL, monotonic() - start, success=False)
        raise

    elapsed = monotonic() - start
    observe_llm_request(SEARCH_PARSER_MODEL, elapsed, success=success)

    return output
