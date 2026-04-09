"""Bing SERP HTML parser."""

from __future__ import annotations

import base64
from urllib.parse import parse_qs, urlparse

from bs4 import BeautifulSoup

from app.pipeline.agents.search import SearchResult, sanitize_url


def _resolve_bing_redirect(url: str) -> str:
    """Decode Bing /ck/a redirect URLs to the actual destination."""
    parsed = urlparse(url)
    if parsed.hostname and "bing.com" in parsed.hostname and parsed.path == "/ck/a":
        qs = parse_qs(parsed.query)
        u_vals = qs.get("u")
        if u_vals:
            token = u_vals[0]
            # Bing encodes: "a1" prefix + base64(actual_url)
            if token.startswith("a1"):
                try:
                    raw = token[2:]
                    # Fix base64 padding
                    raw += "=" * (-len(raw) % 4)
                    decoded = base64.b64decode(raw).decode("utf-8", errors="replace")
                    # Strip trailing non-URL bytes (Bing sometimes appends junk)
                    clean = decoded.split("\x00")[0].split("\n")[0].strip()
                    if clean.startswith("http"):
                        return clean
                except Exception:
                    return url
    return url


def extract_bing_results(html: str) -> list[SearchResult]:
    soup = BeautifulSoup(html, "html.parser")
    results: list[SearchResult] = []
    for li in soup.select("li.b_algo"):
        a_tag = li.select_one("h2 a[href]")
        if not a_tag:
            continue
        href = a_tag["href"]
        if isinstance(href, list):
            href = href[0]
        if not href.startswith("http"):
            continue
        title = a_tag.get_text(strip=True)
        if not title:
            continue
        desc_el = li.select_one("p, div.b_caption p")
        desc = desc_el.get_text(strip=True) if desc_el else None
        resolved = sanitize_url(_resolve_bing_redirect(href))
        # Skip unresolved Bing tracking links (no usable destination URL)
        if "bing.com/ck/a" in resolved:
            continue
        results.append(SearchResult(title=title, url=resolved, description=desc))
    return results
