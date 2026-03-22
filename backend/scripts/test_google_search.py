"""Test Google/Bing search scraping via scrape_search_page task."""

import sys
import time

sys.path.insert(0, ".")

from app.pipeline.scrape_tasks import scrape_search_page


def test_search(label: str, url: str, query: str, use_proxy: bool = True):
    print(f"\n{'=' * 60}")
    print(f"  {label}")
    print(f"{'=' * 60}")

    start = time.monotonic()
    try:
        result = scrape_search_page(url, query, use_proxy)
        elapsed = round(time.monotonic() - start, 1)
        md = result["markdown"]
        has_results = any(
            x in md.lower()
            for x in ["accuweather", "weather.com", "yahoo", "forecast", "temperature"]
        )
        print(f"  Time:        {elapsed}s")
        print(f"  MD length:   {len(md)}")
        print(f"  Has results: {has_results}")
        print(f"  Preview:     {md[:200]}")
    except Exception as e:
        elapsed = round(time.monotonic() - start, 1)
        print(f"  FAILED ({elapsed}s): {e}")


if __name__ == "__main__":
    query = "weather in New York today"
    google_url = "https://www.google.com/search?q=weather+in+New+York+today&hl=en"
    bing_url = "https://www.bing.com/search?q=weather+in+New+York+today&setlang=en"

    test_search("Google navigate + proxy", google_url, query)
    test_search("Bing navigate + proxy", bing_url, query)
