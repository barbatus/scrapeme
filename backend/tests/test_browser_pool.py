"""Tests for CamoufoxBrowserPool: memory tracking, recycling, and basic scraping."""

from __future__ import annotations

import asyncio
from collections.abc import Generator
from typing import Any

import pytest

from app.pipeline.scrape_tasks import scrape_pages
from app.pipeline.scraper.browsers.camoufox_browser import (
    MAX_TOTAL_MEMORY_MB,
    BrowserInstance,
    CamoufoxBrowserPool,
)
from app.pipeline.scraper.browsers.get_session import get_cdp_pool
from app.pipeline.scraper.scrapers import ScraperConfig, scrape_md


@pytest.fixture(scope="module")
def pool() -> Generator[CamoufoxBrowserPool, None, None]:
    """Create a small pool for testing."""
    from dotenv import load_dotenv

    load_dotenv()
    from app.pipeline.scraper.browsers.get_session import get_camoufox

    p = get_camoufox(use_headless=True)
    yield p


class TestBrowserMemory:
    def test_pid_detected(self, pool: CamoufoxBrowserPool) -> None:
        """Each browser instance should have a PID."""
        items: list[BrowserInstance] = []

        async def drain() -> None:
            for _ in range(pool._pool_size):
                items.append(await pool._pool.get())

        pool.execute(drain())

        try:
            for b in items:
                assert b.pid is not None, "Browser PID not detected"
                assert b.pid > 0
        finally:
            for b in items:
                pool._pool.put_nowait(b)

    def test_memory_per_browser(self, pool: CamoufoxBrowserPool) -> None:
        """Each browser should report non-zero memory."""
        items: list[BrowserInstance] = []

        async def drain() -> None:
            for _ in range(pool._pool_size):
                items.append(await pool._pool.get())

        pool.execute(drain())

        try:
            for b in items:
                mem = b.memory()
                assert mem.rss_mb > 0, f"Browser {b.pid} reports 0 RSS"
                print(f"  Browser pid={b.pid}: rss={round(mem.rss_mb)}MB uss={mem.uss_mb}")
        finally:
            for b in items:
                pool._pool.put_nowait(b)

    def test_total_memory(self, pool: CamoufoxBrowserPool) -> None:
        """Total memory should be sum of all browsers."""
        items: list[BrowserInstance] = []

        async def drain() -> None:
            for _ in range(pool._pool_size):
                items.append(await pool._pool.get())

        pool.execute(drain())

        try:
            total = sum(b.memory().rss_mb for b in items)
            assert total > 0, "Total memory is 0"
            print(f"  Total pool memory: {round(total)}MB")
        finally:
            for b in items:
                pool._pool.put_nowait(b)

    def test_memory_below_limit(self, pool: CamoufoxBrowserPool) -> None:
        """Fresh pool should be well below the recycling limit."""
        total = pool._total_memory_mb()
        assert total < MAX_TOTAL_MEMORY_MB, f"Fresh pool at {round(total)}MB exceeds {MAX_TOTAL_MEMORY_MB}MB limit"


class TestBrowserPoolScraping:
    @pytest.mark.timeout(60)
    def test_single_page(self, pool: CamoufoxBrowserPool) -> None:
        """Scrape a single page."""

        r = scrape_pages(
            urls=["https://example.com"], use_proxy=False, max_retry=0, min_markdown_length=10, skip_cdp=True
        )
        assert r["results"][0]["error"] is None

    @pytest.mark.timeout(60)
    def test_4_pages_parallel(self, pool: CamoufoxBrowserPool) -> None:
        """4 pages in parallel (one per browser)."""

        r = scrape_pages(
            urls=["https://example.com", "https://httpbin.org/html", "https://httpbin.org/get", "https://lobste.rs"],
            use_proxy=False,
            max_retry=0,
            min_markdown_length=10,
            skip_cdp=True,
        )
        ok = sum(1 for x in r["results"] if x["error"] is None)
        assert ok == 4, f"Expected 4/4 ok, got {ok}/4"

    @pytest.mark.timeout(120)
    def test_two_sequential_batches(self, pool: CamoufoxBrowserPool) -> None:
        """Two batches reuse browsers without deadlock."""

        for i, urls in enumerate(
            [
                ["https://example.com", "https://httpbin.org/html", "https://httpbin.org/get", "https://lobste.rs"],
                ["https://news.ycombinator.com", "https://crates.io", "https://example.org", "https://httpbin.org/ip"],
            ]
        ):
            r = scrape_pages(urls=urls, use_proxy=False, max_retry=0, min_markdown_length=10, skip_cdp=True)
            ok = sum(1 for x in r["results"] if x["error"] is None)
            assert ok == 4, f"Batch {i + 1}: {ok}/4 ok"

    @pytest.mark.timeout(120)
    def test_memory_after_scraping(self, pool: CamoufoxBrowserPool) -> None:
        """Memory should stay reasonable after scraping."""

        before = pool._total_memory_mb()

        scrape_pages(
            urls=[
                "https://en.wikipedia.org/wiki/Python_(programming_language)",
                "https://en.wikipedia.org/wiki/JavaScript",
            ],
            use_proxy=False,
            max_retry=0,
            min_markdown_length=10,
            skip_cdp=True,
        )

        after = pool._total_memory_mb()
        growth = after - before
        print(f"  Memory: before={round(before)}MB after={round(after)}MB growth={round(growth)}MB")
        assert after < MAX_TOTAL_MEMORY_MB, f"Memory {round(after)}MB exceeds limit {MAX_TOTAL_MEMORY_MB}MB"


class TestCDPPool:
    @pytest.mark.timeout(120)
    def test_cdp_3_pages(self) -> None:
        """CDP pool scrapes 3 pages in parallel via phase2 escalation."""

        cdp_pool = get_cdp_pool()
        assert cdp_pool is not None, "CDP pool not available"

        async def scrape_3() -> list[Any]:
            return list(
                await asyncio.gather(
                    scrape_md(
                        config=ScraperConfig(url="https://example.com", max_retry=0, use_cdp=True),
                        browser=cdp_pool,
                        start_time=0,
                    ),
                    scrape_md(
                        config=ScraperConfig(url="https://httpbin.org/html", max_retry=0, use_cdp=True),
                        browser=cdp_pool,
                        start_time=0,
                    ),
                    scrape_md(
                        config=ScraperConfig(url="https://httpbin.org/get", max_retry=0, use_cdp=True),
                        browser=cdp_pool,
                        start_time=0,
                    ),
                    return_exceptions=True,
                )
            )

        results: list[Any] = cdp_pool.execute(scrape_3())
        ok = sum(1 for r in results if not isinstance(r, BaseException))
        assert ok == 3, f"CDP: {ok}/3 ok"


class TestRecycling:
    @pytest.mark.timeout(120)
    def test_recycle_all(self, pool: CamoufoxBrowserPool) -> None:
        """_recycle_all replaces all browsers."""

        async def get_pids() -> list[int | None]:
            items = []
            for _ in range(pool._pool_size):
                items.append(await pool._pool.get())
            pids = [b.pid for b in items]
            for b in items:
                pool._pool.put_nowait(b)
            return pids

        before_pids = pool.execute(get_pids())
        print(f"  Before PIDs: {before_pids}")

        pool.execute(pool._do_recycle())

        after_pids = pool.execute(get_pids())
        print(f"  After PIDs: {after_pids}")

        assert set(before_pids) != set(after_pids), "Recycling didn't replace browsers"
