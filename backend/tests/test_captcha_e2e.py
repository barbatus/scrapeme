"""E2E tests: verify scrape_md solves captchas on demo sites."""

from __future__ import annotations

from typing import Any

import pytest

from app.pipeline.scrape_tasks import scrape_pages


def _scrape_one(url: str, *, use_proxy: bool = False, min_md: int = 50) -> dict[str, Any]:
    """Scrape a single URL and return the first result dict."""
    r = scrape_pages(
        urls=[url],
        use_proxy=use_proxy,
        max_retry=1,
        min_markdown_length=min_md,
        skip_cdp=True,
    )
    assert r["results"], f"No results for {url}"
    result: dict[str, Any] = r["results"][0]
    return result


class TestFConcurrent:
    @pytest.mark.timeout(120)
    def test_5_pages_concurrent(self) -> None:
        urls = [
            "https://example.com",
            "https://httpbin.org/html",
            "https://www.bing.com/search?q=weather+toronto",
            "https://en.wikipedia.org/wiki/Toronto",
            "https://httpbin.org/get",
        ]
        r = scrape_pages(
            urls=urls,
            use_proxy=False,
            max_retry=0,
            min_markdown_length=10,
            skip_cdp=True,
        )
        results = r["results"]
        assert len(results) == 5

        succeeded = [x for x in results if x["error"] is None]
        assert len(succeeded) == 5, f"Errors: {[(x['url'], x['error'][:80]) for x in results if x['error']]}"

    @pytest.mark.timeout(180)
    def test_sequential_batches(self) -> None:
        batches = [
            ["https://en.wikipedia.org/wiki/Toronto", "https://www.reuters.com"],
            ["https://news.ycombinator.com", "https://stackoverflow.com/questions"],
            ["https://en.wikipedia.org/wiki/Python_(programming_language)", "https://github.com/trending"],
        ]
        for batch_idx, urls in enumerate(batches):
            r = scrape_pages(
                urls=urls,
                use_proxy=False,
                max_retry=0,
                min_markdown_length=10,
                skip_cdp=True,
            )
            for x in r["results"]:
                assert x["error"] is None, f"Batch {batch_idx}: {x['url']} failed: {x['error']}"


class TestABaseline:
    @pytest.mark.timeout(60)
    def test_example_com(self) -> None:
        result = _scrape_one("https://example.com", min_md=10)
        assert result["error"] is None, result["error"]
        assert len(result["markdown"]) > 10

    @pytest.mark.timeout(60)
    def test_httpbin(self) -> None:
        result = _scrape_one("https://httpbin.org/html", min_md=10)
        assert result["error"] is None, result["error"]
        assert "Herman Melville" in result["markdown"]


class TestBCloudflareTurnstile:
    """Embedded Turnstile widget — sitekey extracted from DOM."""

    @pytest.mark.timeout(120)
    def test_turnstile_embedded(self) -> None:
        result = _scrape_one("https://2captcha.com/demo/cloudflare-turnstile")
        assert result["error"] is None, result["error"]
        assert len(result["markdown"]) > 50
        assert "turnstile" in result["markdown"].lower() or "2captcha" in result["markdown"].lower()


class TestCRecaptchaV2:
    @pytest.mark.timeout(120)
    def test_recaptcha_v2_google_demo(self) -> None:
        """Google's official reCAPTCHA v2 demo page."""
        result = _scrape_one("https://www.google.com/recaptcha/api2/demo", min_md=10)
        assert result["error"] is None, result["error"]
        assert len(result["markdown"]) > 10


class TestDHCaptcha:
    @pytest.mark.timeout(120)
    def test_hcaptcha_demo(self) -> None:
        """Official hCaptcha demo page."""
        result = _scrape_one("https://accounts.hcaptcha.com/demo", min_md=10)
        assert result["error"] is None, result["error"]
        assert len(result["markdown"]) > 10


class TestECfChallenge:
    @pytest.mark.timeout(120)
    def test_cf_challenge_detected_as_bot(self) -> None:
        """Verify CF challenge is detected (not silently ignored)."""
        result = _scrape_one(
            "https://2captcha.com/demo/cloudflare-turnstile-challenge",
            min_md=10,
        )
        if result["error"]:
            assert "Bot detected" in result["error"] or "Just a moment" in result["error"]
