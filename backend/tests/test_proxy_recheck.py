"""A proxied page load failing with Firefox's opaque error re-checks the proxy and reports it dead."""

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from hrequests.browser.proxy import Proxy
from playwright.async_api import Error as PlaywrightError

from app.pipeline.scraper.browsers.camoufox_browser import CamoufoxBrowser
from app.pipeline.scraper.exceptions import ProxyUnavailableError
from app.pipeline.scraper.scrapers import DownloadCapture, ScraperConfig, scrape_md


async def test_dead_proxy_fails_the_page_with_the_check_reason_and_is_dropped() -> None:
    # Bypass __init__ so no browser launches and nothing goes through a real proxy.
    browser = CamoufoxBrowser.__new__(CamoufoxBrowser)
    browser.__dict__.update(
        _closed=True,
        _browser=MagicMock(),
        _cache=MagicMock(),
        _scraped_url_count=0,
        _proxy_recheck_lock=asyncio.Lock(),
        _proxy_rechecked=False,
        _proxy_failure=None,
        proxy=Proxy.from_url("http://user:pwd@proxy.test:1000"),
        mobile_proxy=None,
        has_proxy=True,
    )
    page = AsyncMock()
    page.page = MagicMock()
    page.goto.side_effect = PlaywrightError("Page.goto: <unknown error>")
    check = AsyncMock(side_effect=RuntimeError("proxy check returned HTTP 402"))

    with (
        patch.object(CamoufoxBrowser, "_check_proxy", check),
        patch.object(CamoufoxBrowser, "async_new_page", AsyncMock(return_value=page)),
        patch.object(DownloadCapture, "wait", AsyncMock(return_value=None)),
    ):
        with pytest.raises(ProxyUnavailableError) as exc:
            await scrape_md(config=ScraperConfig(url="https://example.com", use_proxy=True), browser=browser)
        assert await browser.recheck_proxy() == "proxy check returned HTTP 402"

    assert str(exc.value) == "Proxy unavailable on https://example.com: proxy check returned HTTP 402"
    assert check.await_count == 1
    assert browser.proxy is None
    assert not browser.has_proxy
    browser._cache.set.assert_called_once()
    assert browser._cache.set.call_args.args[1:] == ("", 1)
