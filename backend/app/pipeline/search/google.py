"""Google SERP HTML parser."""

from __future__ import annotations

from urllib.parse import parse_qs, urlparse

from bs4 import BeautifulSoup

from app.pipeline.agents.search import SearchResult, sanitize_url


def extract_google_results(html: str) -> list[SearchResult]:
    soup = BeautifulSoup(html, "html.parser")
    results: list[SearchResult] = []
    seen_urls: set[str] = set()

    # Find all <a> tags containing an <h3> — the universal pattern for Google organic results
    for a_tag in soup.select("a:has(h3)"):
        raw_href = a_tag.get("href", "")
        href: str = raw_href[0] if isinstance(raw_href, list) else raw_href or ""
        # Resolve Google redirect URLs (/url?q=...)
        if href.startswith("/url?"):
            parsed = urlparse(href)
            qs = parse_qs(parsed.query)
            href = str(qs.get("q", [href])[0])
        if not href.startswith("http"):
            continue
        href = sanitize_url(href)
        if href in seen_urls:
            continue
        seen_urls.add(href)

        h3 = a_tag.select_one("h3")
        title = h3.get_text(strip=True) if h3 else ""
        if not title:
            continue

        # Try to find a description in a sibling or parent container
        container = a_tag.parent
        desc = None
        if container:
            for sel in ["div.VwiC3b", "span.st", "div[data-sncf]", "span[data-sncf]"]:
                desc_el = container.select_one(sel)
                if desc_el:
                    desc = desc_el.get_text(strip=True)
                    break

        results.append(SearchResult(title=title, url=href, description=desc))
    return results
