"""E2E API test: scrape a real URL through the full pipeline with PostgreSQL testcontainer."""

from __future__ import annotations

import pytest
from httpx import AsyncClient

TARGET_URL = "https://books.toscrape.com/"


@pytest.mark.timeout(120)
async def test_scrape_e2e(client: AsyncClient):
    """POST /api/v2/scrape against a real site, running the full scrape pipeline in-process."""

    resp = await client.post(
        "/api/v2/scrape",
        json={"url": TARGET_URL},
    )

    assert resp.status_code == 200, resp.text
    body = resp.json()

    assert body["success"] is True
    assert body["data"] is not None

    results = body["data"]["results"]
    assert TARGET_URL in results

    page = results[TARGET_URL]
    assert page["content"] is not None
    assert len(page["content"]) > 100, "Expected substantial markdown content"

    assert body["data"]["pages_scraped"] == 1


@pytest.mark.timeout(120)
async def test_scrape_e2e_with_extraction(client: AsyncClient):
    """Scrape books.toscrape.com and extract all book titles via LLM."""

    resp = await client.post(
        "/api/v2/scrape",
        json={
            "url": TARGET_URL,
            "models": ["deepseek/deepseek-chat-v3-0324"],
            "prompt": "Extract all book titles from the page",
            "schema": {
                "type": "object",
                "properties": {
                    "books": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "List of book titles",
                    }
                },
                "required": ["books"],
            },
        },
    )

    assert resp.status_code == 200, resp.text
    body = resp.json()

    assert body["success"] is True

    page = body["data"]["results"][TARGET_URL]
    assert page["content"] is not None

    extracted = page["extracted"]
    assert extracted is not None, "Expected extraction results"

    books = extracted["books"]
    assert isinstance(books, list)
    assert len(books) == 20, f"Expected at least 5 books, got {len(books)}"

    assert body["data"]["extractions_completed"] == 1
