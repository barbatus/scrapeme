"""Pre-set consent cookies for sites that require server-side consent."""

from __future__ import annotations

from playwright._impl._api_structures import SetCookieParam

CONSENT_COOKIES: list[SetCookieParam] = [
    # Google / YouTube (SOCS = protobuf-encoded EU consent acceptance)
    {"name": "SOCS", "value": "CAESHAgCEhJnd3NfMjAyNDAzMTItMF9SQzIaBgiA_LivBg", "domain": ".google.com", "path": "/"},
    {"name": "CONSENT", "value": "YES+cb", "domain": ".google.com", "path": "/"},
    {"name": "SOCS", "value": "CAESHAgCEhJnd3NfMjAyNDAzMTItMF9SQzIaBgiA_LivBg", "domain": ".youtube.com", "path": "/"},
    {"name": "CONSENT", "value": "YES+cb", "domain": ".youtube.com", "path": "/"},
    # Microsoft / Bing
    {"name": "MSCC", "value": "NR", "domain": ".microsoft.com", "path": "/"},
    {"name": "MSCC", "value": "NR", "domain": ".bing.com", "path": "/"},
]
