"""Test Camoufox against FingerprintJS Pro bot detection.

Verifies that Camoufox is not flagged as a bot and has a low suspect score.
Requires FPJS_PUBLIC_KEY and FPJS_SECRET_KEY in settings/.env.
"""

from __future__ import annotations

import asyncio
import time

import httpx
import pytest

from app.pipeline.scraper.browsers.camoufox_browser import CamoufoxBrowser
from app.settings import settings

FPJS_API_BASES = {
    "eu": "https://eu.api.fpjs.io",
    "us": "https://api.fpjs.io",
    "ap": "https://ap.api.fpjs.io",
}

pytestmark = pytest.mark.skipif(
    not settings.fpjs_public_key or not settings.fpjs_secret_key,
    reason="FPJS_PUBLIC_KEY / FPJS_SECRET_KEY not configured",
)


@pytest.fixture(scope="module")
def browser() -> CamoufoxBrowser:
    b = CamoufoxBrowser(use_headless=True)
    yield b  # type: ignore[misc]
    b.close()


async def _run_fingerprint(browser: CamoufoxBrowser) -> dict:
    """Run FingerprintJS in Camoufox and return client + server results."""
    public_key = settings.fpjs_public_key
    region = settings.fpjs_region

    sesh = await browser.async_new_page(accept_downloads=True)
    try:
        await sesh.goto("https://www.iana.org/help/example-domains", wait_until="load")

        await sesh.evaluate("window.__fpResult = null; window.__fpError = null;")
        await sesh.page.add_script_tag(
            content=(
                f"import('https://fpjscdn.net/v4/{public_key}')"
                f".then(FP => FP.start({{region: '{region}'}}))"
                ".then(fp => fp.get())"
                ".then(r => { window.__fpResult = r; })"
                ".catch(e => { window.__fpError = e.message || String(e); });"
            ),
            type="module",
        )

        for _ in range(60):
            result = await sesh.evaluate("window.__fpResult")
            error = await sesh.evaluate("window.__fpError")
            if result or error:
                break
            await asyncio.sleep(0.5)

        if error:
            return {"error": error}
        if not result:
            return {"error": "FingerprintJS did not complete in 30s"}

        request_id = result.get("event_id") or result.get("requestId")
    finally:
        await browser.async_release_page(sesh)

    # Query server API
    time.sleep(2)
    api_base = FPJS_API_BASES.get(region, FPJS_API_BASES["us"])
    resp = httpx.get(
        f"{api_base}/events/{request_id}",
        headers={"Auth-API-Key": settings.fpjs_secret_key},
        timeout=30,
    )
    resp.raise_for_status()
    server = resp.json()

    products = server.get("products", {})
    return {
        "request_id": request_id,
        "bot": products.get("botd", {}).get("data", {}).get("bot", {}),
        "tampering": products.get("tampering", {}).get("data", {}),
        "suspect_score": products.get("suspectScore", {}).get("data", {}).get("result"),
        "developer_tools": products.get("developerTools", {}).get("data", {}).get("result"),
    }


def test_not_detected_as_bot(browser: CamoufoxBrowser) -> None:
    """Camoufox should not be flagged as a bot by FingerprintJS Pro."""
    result = browser.execute(_run_fingerprint(browser))

    assert "error" not in result, f"FingerprintJS error: {result['error']}"
    assert result["bot"]["result"] == "notDetected", f"Detected as bot: {result['bot']}"


def test_suspect_score_below_threshold(browser: CamoufoxBrowser) -> None:
    """Suspect score should be low (<=8), confirming anti-detection works."""
    result = browser.execute(_run_fingerprint(browser))

    assert "error" not in result, f"FingerprintJS error: {result['error']}"
    score = result["suspect_score"]
    assert score is not None, "No suspect score returned"
    assert score <= 8, (
        f"Suspect score {score} exceeds threshold. "
        f"Tampering: {result['tampering']}, DevTools: {result['developer_tools']}"
    )
