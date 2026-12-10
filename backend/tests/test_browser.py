"""Tests for CamoufoxBrowser: basic scraping and batch concurrency."""

from __future__ import annotations

import asyncio
import functools
import re
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from app.pipeline.scrape_tasks import scrape_pages
from app.pipeline.scraper.browsers.camoufox_browser import CamoufoxBrowser, ProxyAuth
from app.pipeline.scraper.scrapers import ScraperConfig, scrape_md
from app.settings import settings


@pytest.fixture(scope="module")
def browser():
    """Create a browser for testing (no proxy)."""
    b = CamoufoxBrowser(use_headless=True)
    yield b
    b.close()


@pytest.fixture(scope="module")
def browser_with_proxy():
    """Create a browser with proxy credentials (proxy applied per-context)."""
    b = CamoufoxBrowser(
        proxy_auth=ProxyAuth(username=settings.proxy_username, key=settings.proxy_pwd),
        use_headless=True,
    )
    yield b
    b.close()


class TestBasicScraping:
    @pytest.mark.timeout(30)
    def test_single_page(self, browser: CamoufoxBrowser):
        """Scrape a single page."""

        async def scrape():
            return await scrape_md(
                config=ScraperConfig(url="https://example.com"),
                browser=browser,
            )

        result = browser.execute(scrape())
        assert result.markdown
        assert "example" in result.markdown.lower()

    @pytest.mark.timeout(120)
    def test_concurrent_pages(self, browser: CamoufoxBrowser):
        """Scrape 4 pages concurrently on the same browser."""
        urls = [
            "https://example.com",
            "https://www.iana.org/help/example-domains",
            "https://example.org",
            "https://www.iana.org/domains/root/servers",
        ]

        async def scrape_all():
            return list(
                await asyncio.gather(
                    *[
                        scrape_md(
                            config=ScraperConfig(url=url),
                            browser=browser,
                        )
                        for url in urls
                    ],
                    return_exceptions=True,
                )
            )

        results = browser.execute(scrape_all())
        ok = sum(1 for r in results if not isinstance(r, BaseException) and r.markdown)
        print(f"  Concurrent: {ok}/{len(urls)} ok")
        assert ok >= 4, f"Expected at least 4 successes, got {ok}"


class TestBrokenProxy:
    @pytest.mark.timeout(60)
    def test_broken_proxy_does_not_hang(self) -> None:
        """A browser with broken proxy creds should report has_proxy=False
        and scrape_md should complete quickly (not hang) regardless of whether
        the page triggers bot detection or loads successfully without proxy."""
        browser = CamoufoxBrowser(
            proxy_auth=ProxyAuth(username="broken", key="broken"),
            use_headless=True,
            block_images=True,
        )
        try:
            assert browser.has_proxy is False, "Broken proxy credentials should result in has_proxy=False"

            config = ScraperConfig(
                url="https://www.gurufocus.com/guru/list",
                use_proxy=True,
                block_images=True,
            )

            try:
                result = browser.execute(scrape_md(config=config, browser=browser))
                assert not result.stats.proxy_used or not browser.has_proxy
            except Exception:
                pass  # Any exception is fine — the point is it didn't hang
        finally:
            browser.close()


class TestProxyScraping:
    @pytest.mark.timeout(60)
    def test_proxy_single_page(self, browser_with_proxy: CamoufoxBrowser):
        """Scrape a single page through the proxy."""

        async def scrape():
            return await scrape_md(
                config=ScraperConfig(url="https://www.iana.org/", use_proxy=True, min_markdown_length=0),
                browser=browser_with_proxy,
            )

        result = browser_with_proxy.execute(scrape())
        assert result.markdown
        print(f"  Proxy IP response: {result.markdown[:200]}")

    @pytest.mark.timeout(120)
    def test_proxy_concurrent_pages(self, browser_with_proxy: CamoufoxBrowser):
        """Scrape 4 pages concurrently through the proxy."""
        urls = [
            "https://example.com",
            "https://www.iana.org/",
            "https://example.org",
            "https://www.iana.org/help/example-domains",
        ]

        async def scrape_all():
            return list(
                await asyncio.gather(
                    *[
                        scrape_md(
                            config=ScraperConfig(url=url, use_proxy=True, min_markdown_length=0),
                            browser=browser_with_proxy,
                        )
                        for url in urls
                    ],
                    return_exceptions=True,
                )
            )

        results = browser_with_proxy.execute(scrape_all())
        ok = sum(1 for r in results if not isinstance(r, BaseException) and r.markdown)
        print(f"  Proxy concurrent: {ok}/{len(urls)} ok")
        assert ok >= 4, f"Expected at least 4 successes, got {ok}"


class TestBatchScraping:
    @pytest.mark.timeout(500)
    def test_30_pages_in_batches(self, monkeypatch: pytest.MonkeyPatch):
        """Scrape 30 pages in 6 batches of 5."""
        _test_browser = CamoufoxBrowser(use_headless=True)
        monkeypatch.setattr("app.pipeline.scrape_tasks.get_camoufox", lambda **kw: _test_browser)
        monkeypatch.setattr("app.pipeline.scraper.browsers.get_session._camoufox", None)
        urls = [
            # Batch 1
            "https://finance.yahoo.com/news/",
            "https://www.cnbc.com/world/",
            "https://www.investopedia.com/terms/s/stock.asp",
            "https://www.fool.com/investing/stock-market/",
            "https://www.marketwatch.com/investing",
            # Batch 2
            "https://seekingalpha.com/market-news",
            "https://www.thestreet.com/markets",
            "https://www.benzinga.com/news",
            "https://www.gurufocus.com/news",
            "https://www.tipranks.com/news",
            # Batch 3
            "https://example.com",
            "https://example.org",
            "https://www.iana.org/help/example-domains",
            "https://www.iana.org/domains/reserved",
            "https://finance.yahoo.com/sectors/technology/",
            # Batch 4
            "https://www.cnbc.com/technology/",
            "https://www.investopedia.com/terms/b/bond.asp",
            "https://www.fool.com/retirement/",
            "https://www.marketwatch.com/economy-politics",
            "https://www.thestreet.com/technology",
            # Batch 5
            "https://finance.yahoo.com/sectors/energy/",
            "https://www.cnbc.com/energy/",
            "https://www.investopedia.com/terms/e/etf.asp",
            "https://www.fool.com/investing/how-to-invest/",
            "https://www.marketwatch.com/personal-finance",
            # Batch 6
            "https://www.thestreet.com/investing",
            "https://www.benzinga.com/analyst-ratings",
            "https://www.gurufocus.com/guru/list",
            "https://example.com/",
            "https://www.iana.org/domains/root/servers",
        ]

        batch_size = 5
        total_ok = 0
        total_err = 0

        for i in range(0, len(urls), batch_size):
            batch = urls[i : i + batch_size]
            batch_num = i // batch_size + 1
            print(f"\n  Batch {batch_num}: scraping {len(batch)} pages...")

            raw = scrape_pages(urls=batch, skip_cdp=True)
            results = raw["results"]

            ok = sum(1 for r in results if not r.get("error"))
            err = sum(1 for r in results if r.get("error"))
            total_ok += ok
            total_err += err

            print(f"  Batch {batch_num}: {ok} ok, {err} errors")

        print(f"\n  Total: {total_ok}/{len(urls)} ok, {total_err} errors")
        assert total_ok >= 25, f"Expected at least 25/30 successes, got {total_ok}"


CONTEXTS = 30
ROUNDS = 3
UBO_BACKGROUND_LOAD = re.compile(r"DocumentChannelParent Init \[this=\w+, uri=moz-extension://[^/]+/background")


class _QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, *args: object) -> None:
        pass


@pytest.fixture(scope="module")
def local_site(tmp_path_factory: pytest.TempPathFactory):
    root = tmp_path_factory.mktemp("site")
    text = "<p>" + "Many concurrent contexts, each closed after its page loads. " * 10 + "</p>"
    for i in range(CONTEXTS):
        (root / f"p{i}.html").write_text(
            f'<html><head><link rel="stylesheet" href="s{i}.css"></head>'
            f'<body><h1>Page {i}</h1>{text}<img src="i{i}.png"></body></html>'
        )
    server = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(_QuietHandler, directory=str(root)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


class TestManyContexts:
    @pytest.mark.timeout(400)
    def test_concurrent_contexts_do_not_hang(
        self, local_site: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """daijro/camoufox#279: page.goto hung after ~20 concurrent contexts with uBO and request interception."""
        monkeypatch.setenv("MOZ_LOG", "DocumentChannel:5")
        monkeypatch.setenv("MOZ_LOG_FILE", str(tmp_path / "moz"))
        browser = CamoufoxBrowser(use_headless=True)
        try:
            for round_num in range(ROUNDS):

                async def scrape_all() -> list[object]:
                    return await asyncio.gather(
                        *[
                            scrape_md(
                                config=ScraperConfig(url=f"{local_site}/p{i}.html", min_markdown_length=0, timeout=60),
                                browser=browser,
                            )
                            for i in range(CONTEXTS)
                        ],
                        return_exceptions=True,
                    )

                results = browser.execute(asyncio.wait_for(scrape_all(), timeout=120))
                errors = [r for r in results if isinstance(r, BaseException)]
                print(f"  Round {round_num + 1}: {CONTEXTS - len(errors)}/{CONTEXTS} ok {errors[:3]}")
                assert not errors, f"round {round_num + 1}: {len(errors)} of {CONTEXTS} failed: {errors[:3]}"
        finally:
            browser.close()

        logs = [p for p in tmp_path.iterdir() if p.name.startswith("moz")]
        loads = sum(len(UBO_BACKGROUND_LOAD.findall(p.read_text(errors="replace"))) for p in logs)
        print(f"  uBO background page loads: {loads} in {[(p.name, p.stat().st_size) for p in logs]}")
        assert any(p.stat().st_size for p in logs), "Firefox wrote no MOZ_LOG output, so uBO starts cannot be counted"
        assert loads == 1, f"uBO should start exactly once per launch, started {loads} times"
