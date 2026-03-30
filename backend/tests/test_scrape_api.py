"""E2E API test: scrape a real URL through the full pipeline with PostgreSQL testcontainer."""

from __future__ import annotations

import asyncio

import pytest
from httpx import AsyncClient

TARGET_URL = "https://books.toscrape.com/"


@pytest.mark.timeout(120)
async def test_scrape_e2e(client: AsyncClient) -> None:
    """POST /api/v2/scrape against a real site, running the full scrape pipeline in-process."""

    resp = await client.post(
        "/api/v2/scrape",
        json={"urls": [TARGET_URL]},
    )

    assert resp.status_code == 200, resp.text
    body = resp.json()

    assert body["data"] is not None
    assert body["error"] is None

    responses = body["data"]["scrapes"]
    assert len(responses) == 1

    page = responses[0]
    assert page["url"] == TARGET_URL
    assert page["markdown"] is not None
    assert len(page["markdown"]) > 100, "Expected substantial markdown content"


@pytest.mark.timeout(120)
async def test_scrape_e2e_with_extraction(client: AsyncClient) -> None:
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

    page = body["data"]["scrapes"][0]
    assert page["markdown"] is not None

    extraction = page["extraction"]
    assert extraction is not None, "Expected extraction results"

    books = extraction["books"]
    assert isinstance(books, list)
    assert len(books) == 20, f"Expected 20 books, got {len(books)}"
    assert all(isinstance(b, str) for b in books), "All books should be strings"


@pytest.mark.timeout(120)
async def test_scrape_async_poll(client: AsyncClient) -> None:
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
            assert status_body["error"] is None
            assert isinstance(status_body["progress"], int)
            assert isinstance(status_body["elapsed_sec"], int | float)
            responses = status_body["result"]["scrapes"]
            assert len(responses) == 1
            page = responses[0]
            assert page["url"] == TARGET_URL
            assert page["markdown"] is not None
            assert page["stats"] is not None
            return

        assert status_body["status"] in ("pending", "running"), f"Unexpected status: {status_body['status']}"
        await asyncio.sleep(1)

    pytest.fail("Execution did not complete within timeout")
