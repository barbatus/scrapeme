"""E2E test: Google search with proxy, extraction, and bot detection verification."""

from __future__ import annotations

from collections.abc import Generator
from unittest.mock import patch

import pytest
from httpx import AsyncClient


@pytest.fixture(autouse=True)
def _patch_services() -> Generator[None, None, None]:
    with (
        patch("app.services.domain_state.get_redis"),
        patch("app.services.scrape_cache.get_redis"),
    ):
        yield


@pytest.mark.timeout(180)
async def test_google_search_with_extraction(client: AsyncClient) -> None:
    """Search 'weather Toronto' via Google with proxy, extract weather data, verify no bot detection."""

    resp = await client.post(
        "/api/v2/scrape",
        json={
            "search": "weather Toronto",
            "search_limit": 2,
            "use_proxy": True,
            "use_cache": False,
            "models": ["openai/gpt-5-mini"],
            "prompt": "Extract weather details",
            "schema": {
                "type": "object",
                "properties": {
                    "temperature": {"type": "string"},
                    "conditions": {"type": "string"},
                },
                "required": ["temperature", "conditions"],
            },
        },
    )

    assert resp.status_code == 200, resp.text
    body = resp.json()
    data = body["data"]
    assert data is not None, f"No data in response: {body}"

    search_stats = data.get("search_stats")
    assert search_stats is not None
    assert search_stats["engine_used"] in ("google", "bing")

    search_results = data.get("search") or []
    assert len(search_results) > 0

    for result in search_results:
        url = result["url"]
        md = result.get("markdown") or ""
        err = result.get("error")

        assert "bot detected" not in (err or "").lower(), f"Bot detected on {url}: {err}"
        assert len(md) > 200, f"Expected substantial content for {url}, got {len(md)} chars"

    extractions = [r["extraction"] for r in search_results if r.get("extraction")]
    assert len(extractions) > 0, "Expected at least one extraction result"

    for ext in extractions:
        assert "temperature" in ext, f"Missing temperature in {ext}"
        assert "conditions" in ext, f"Missing conditions in {ext}"
