"""E2E API test: scrape a real URL through the full pipeline with PostgreSQL testcontainer."""

from __future__ import annotations

import asyncio

import pytest
from httpx import AsyncClient

TARGET_URL = "https://books.toscrape.com/"


@pytest.mark.timeout(120)
async def test_scrape_e2e(client: AsyncClient):
    """POST /api/v2/scrape against a real site, running the full scrape pipeline in-process."""

    resp = await client.post(
        "/api/v2/scrape",
        json={"urls": [TARGET_URL]},
    )

    assert resp.status_code == 200, resp.text
    body = resp.json()

    assert body["data"] is not None

    responses = body["data"]["responses"]
    assert len(responses) == 1

    page = responses[0]
    assert page["url"] == TARGET_URL
    assert page["markdown"] is not None
    assert len(page["markdown"]) > 100, "Expected substantial markdown content"

    assert body["data"]["pages_scraped"] == 1


@pytest.mark.timeout(120)
async def test_scrape_e2e_with_extraction(client: AsyncClient):
    """Scrape books.toscrape.com and extract all book titles via LLM."""

    resp = await client.post(
        "/api/v2/scrape",
        json={
            "urls": [TARGET_URL],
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

    page = body["data"]["responses"][0]
    assert page["markdown"] is not None

    extracted = page["extracted"]
    assert extracted is not None, "Expected extraction results"

    books = extracted["books"]
    assert isinstance(books, list)
    assert len(books) == 20, f"Expected 20 books, got {len(books)}"

    assert body["data"]["extractions_completed"] == 1


@pytest.mark.timeout(120)
async def test_scrape_async_poll(client: AsyncClient):
    """POST /api/v2/scrape with async=true, then poll GET /api/v2/scrape/{id} until completed."""

    resp = await client.post(
        "/api/v2/scrape",
        json={"urls": [TARGET_URL], "async": True},
    )

    assert resp.status_code == 200, resp.text
    body = resp.json()

    execution_id = body["execution_id"]
    assert execution_id is not None
    assert body["data"] is None, "Async response should not include data"

    # Poll until completed
    for _ in range(60):
        status_resp = await client.get(f"/api/v2/scrape/{execution_id}")
        assert status_resp.status_code == 200, status_resp.text
        status_body = status_resp.json()

        if status_body["status"] == "completed":
            assert status_body["result"] is not None
            responses = status_body["result"]["responses"]
            assert len(responses) == 1
            assert responses[0]["url"] == TARGET_URL
            assert responses[0]["markdown"] is not None
            return

        assert status_body["status"] in ("pending", "running"), f"Unexpected status: {status_body['status']}"
        await asyncio.sleep(1)

    pytest.fail("Execution did not complete within timeout")
