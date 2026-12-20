"""Client for a remote browser session — the agent-facing API over CDP.

    session = httpx.post(f"{api}/api/v2/sessions", json={"url": "https://example.com"}).json()
    async with await BrowserClient.connect(session["ws_url"], session["token"]) as browser:
        page = await browser.snapshot()          # numbered interactive elements
        await browser.click(ref=page["elements"][0]["ref"])
        await browser.type("hello")

Each method is one or two CDP commands; `send` gives raw CDP for anything else.
Standalone on purpose (only needs `websockets`), so it can be copied into an
agent or app that lives outside this backend.
"""

from __future__ import annotations

import asyncio
import base64
import itertools
import json
from typing import Any, Self

from websockets.asyncio.client import ClientConnection, connect


class CDPError(RuntimeError):
    pass


class BrowserClient:
    def __init__(self, ws: ClientConnection) -> None:
        self._ws = ws
        self._ids = itertools.count(1)
        self._pending: dict[int, asyncio.Future[dict[str, Any]]] = {}
        self._event_waiters: dict[str, list[asyncio.Future[dict[str, Any]]]] = {}
        self._reader = asyncio.create_task(self._read())
        self._page_session = ""

    @classmethod
    async def connect(cls, ws_url: str, token: str) -> Self:
        ws = await connect(ws_url, additional_headers={"Authorization": f"Bearer {token}"}, max_size=None)
        self = cls(ws)
        try:
            targets = (await self.send("Target.getTargets", page=False))["targetInfos"]
            target_id = next(t["targetId"] for t in targets if t["type"] == "page")
            attached = await self.send("Target.attachToTarget", {"targetId": target_id, "flatten": True}, page=False)
            self._page_session = attached["sessionId"]
            await self.send("Page.enable")
        except BaseException:
            await self.close()
            raise
        return self

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.close()

    async def close(self) -> None:
        self._reader.cancel()
        await self._ws.close()

    # -- agent API ---------------------------------------------------------

    async def goto(self, url: str, timeout: float = 30) -> None:
        """Navigate and wait for the page's load event."""
        # Juggler needs the frame id; getFrameTree also waits for a fresh tab to have one.
        frame_id = (await self.send("Page.getFrameTree"))["frameTree"]["frame"]["id"]
        loaded = self._wait_for_event("Page.loadEventFired")
        await self.send("Page.navigate", {"url": url, "frameId": frame_id}, timeout=timeout)
        await asyncio.wait_for(loaded, timeout)

    async def snapshot(self, screenshot: bool = False) -> dict[str, Any]:
        """Return url, title, viewport and the visible interactive elements.

        Each element has a `ref` for `click`, plus tag, role, name and its
        viewport box. With screenshot=True, `screenshot` is a base64 JPEG of
        the same viewport.
        """
        return await self.send("Foxbridge.getSnapshot", {"screenshot": screenshot})

    async def click(self, ref: int | None = None, x: float | None = None, y: float | None = None) -> None:
        """Click an element from the last snapshot, or a viewport coordinate."""
        params: dict[str, Any] = {"ref": ref} if ref is not None else {"x": x, "y": y}
        await self.send("Foxbridge.click", params)

    async def type(self, text: str) -> None:
        """Type into the focused element (click it first)."""
        await self.send("Input.insertText", {"text": text})

    async def screenshot(self) -> bytes:
        """JPEG of the current viewport."""
        return base64.b64decode((await self.snapshot(screenshot=True))["screenshot"])

    async def evaluate(self, expression: str) -> Any:
        result = await self.send("Runtime.evaluate", {"expression": expression, "returnByValue": True})
        if "exceptionDetails" in result:
            raise CDPError(f"evaluate failed: {result['exceptionDetails']}")
        return result.get("result", {}).get("value")

    # -- CDP ---------------------------------------------------------------

    async def send(
        self, method: str, params: dict[str, Any] | None = None, *, timeout: float = 30, page: bool = True
    ) -> dict[str, Any]:
        """Send a raw CDP command (to the page by default) and return its result."""
        msg_id = next(self._ids)
        message: dict[str, Any] = {"id": msg_id, "method": method, "params": params or {}}
        if page:
            message["sessionId"] = self._page_session
        future: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._pending[msg_id] = future
        try:
            await self._ws.send(json.dumps(message))
            return await asyncio.wait_for(future, timeout)
        finally:
            self._pending.pop(msg_id, None)

    def _wait_for_event(self, method: str) -> asyncio.Future[dict[str, Any]]:
        future: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._event_waiters.setdefault(method, []).append(future)
        return future

    async def _read(self) -> None:
        error: BaseException = CDPError("connection closed")
        try:
            async for raw in self._ws:
                msg = json.loads(raw)
                if "id" in msg:
                    future = self._pending.get(msg["id"])
                    if future and not future.done():
                        if "error" in msg:
                            future.set_exception(CDPError(f"{msg['error'].get('message', msg['error'])}"))
                        else:
                            future.set_result(msg.get("result", {}))
                else:
                    for waiter in self._event_waiters.pop(msg.get("method", ""), []):
                        if not waiter.done():
                            waiter.set_result(msg.get("params", {}))
        except Exception as e:  # noqa: BLE001 — surfaced to every caller below
            error = e
        finally:
            waiters = [w for ws in self._event_waiters.values() for w in ws]
            for future in [*self._pending.values(), *waiters]:
                if not future.done():
                    future.set_exception(error)
                    future.exception()  # mark retrieved: an abandoned waiter is not an error
