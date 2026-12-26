"""CDP gateway — the only public entry to browser pods.

Clients connect to ws://gateway/sessions/<session_id> with their session token
("Authorization: Bearer <token>", or "?token=<token>" where headers cannot be
set). The gateway asks the API whether the token is valid and which browser pod
holds the session, then relays WebSocket frames both ways without parsing them.

Run: python -m app.gateway

Standalone on purpose: it imports nothing from the app, so it deploys and
restarts independently of the API and does not need the API's settings.
"""

from __future__ import annotations

import asyncio
import logging
import os
from urllib.parse import parse_qs, urlsplit

import httpx
from websockets.asyncio.client import connect
from websockets.asyncio.server import ServerConnection, serve
from websockets.exceptions import ConnectionClosed

logger = logging.getLogger("gateway")

API_URL = os.environ.get("API_INTERNAL_URL", "http://api:8000")
FOXBRIDGE_TOKEN = os.environ.get("FOXBRIDGE_TOKEN", "")
PORT = int(os.environ.get("GATEWAY_PORT", "9223"))
REAUTHORIZE_INTERVAL = 60  # seconds

_http = httpx.AsyncClient(base_url=API_URL, timeout=10)


async def _authorize(session_id: str, token: str) -> str | None:
    """Return the session's upstream CDP URL, or None if the API refuses."""
    try:
        resp = await _http.get(
            f"/api/v2/sessions/{session_id}/authorize",
            headers={"Authorization": f"Bearer {token}"},
        )
    except httpx.HTTPError:
        logger.warning("gateway.api_unreachable", exc_info=True)
        return None
    return resp.json()["upstream"] if resp.status_code == 200 else None


async def _handle(client: ServerConnection) -> None:
    request = client.request
    if request is None:
        return
    url = urlsplit(request.path)
    session_id = url.path.removeprefix("/sessions/")
    token = request.headers.get("Authorization", "").removeprefix("Bearer").strip()
    token = token or parse_qs(url.query).get("token", [""])[0]

    upstream_url = await _authorize(session_id, token)
    if not upstream_url:
        await client.close(4401, "unauthorized")
        return

    active = False

    async def pump(src: ServerConnection, dst: ServerConnection) -> None:
        nonlocal active
        async for message in src:
            active = True
            await dst.send(message)

    async def keepalive() -> None:
        # Re-authorizing reports activity to the API (which resets the session's
        # idle timer) and drops the connection once the session is gone.
        nonlocal active
        while True:
            await asyncio.sleep(REAUTHORIZE_INTERVAL)
            if active and not await _authorize(session_id, token):
                return
            active = False

    try:
        async with connect(
            upstream_url,
            additional_headers={"Authorization": f"Bearer {FOXBRIDGE_TOKEN}"},
            max_size=None,
        ) as upstream:
            tasks = [
                asyncio.create_task(pump(client, upstream)),  # type: ignore[arg-type]
                asyncio.create_task(pump(upstream, client)),  # type: ignore[arg-type]
                asyncio.create_task(keepalive()),
            ]
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in tasks:
                task.cancel()
    except (ConnectionClosed, OSError):
        logger.info(f"gateway.upstream_lost session={session_id}")
    await client.close()


async def main() -> None:
    logging.basicConfig(level=logging.INFO)
    async with serve(_handle, "0.0.0.0", PORT, max_size=None) as server:  # noqa: S104
        logger.info(f"gateway.listening port={PORT} api={API_URL}")
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main())
