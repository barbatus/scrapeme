"""Smoke test for browser sessions against a running stack.

    docker compose up api worker-session gateway
    python scripts/session_smoke.py [http://localhost:8000]

Creates two sessions and checks auth, isolation, snapshot/click and teardown.
"""

import asyncio
import importlib.util
import sys
from pathlib import Path

import httpx

# Loaded by path so the script needs no app settings.
_spec = importlib.util.spec_from_file_location("bc", Path(__file__).parent.parent / "app/services/browser_client.py")
bc = importlib.util.module_from_spec(_spec)  # type: ignore[arg-type]
_spec.loader.exec_module(bc)  # type: ignore[union-attr]

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000"
API = f"{BASE}/api/v2/sessions"
results: list[bool] = []


def check(name: str, ok: object, detail: object = "") -> None:
    results.append(bool(ok))
    print("PASS" if ok else "FAIL", name, detail, flush=True)


async def until(condition: object, timeout: float = 60) -> object:
    """Poll an async condition until it returns something truthy (sessions go through a slow proxy)."""
    deadline = asyncio.get_running_loop().time() + timeout
    while True:
        try:
            result = await condition()  # type: ignore[operator]
        except bc.CDPError:
            result = None  # page still loading
        if result or asyncio.get_running_loop().time() > deadline:
            return result
        await asyncio.sleep(1)


async def fails(coro: object) -> bool:
    try:
        await coro  # type: ignore[misc]
    except Exception:  # noqa: BLE001 — any refusal counts
        return True
    return False


async def main() -> None:
    async with httpx.AsyncClient(timeout=120) as http:
        first = await http.post(API, json={"url": "https://example.com"})
        check("create session", first.status_code == 200, first.text[:200])
        s1, s2 = first.json(), (await http.post(API, json={})).json()
        url1 = f"{API}/{s1['session_id']}"
        wrong, right = {"Authorization": "Bearer nope"}, {"Authorization": f"Bearer {s1['token']}"}

        check("status ready", (await http.get(url1)).json()["status"] == "ready")
        check("authorize rejects wrong token", (await http.get(f"{url1}/authorize", headers=wrong)).status_code == 404)
        check("delete rejects wrong token", (await http.delete(url1, headers=wrong)).status_code == 404)
        stolen = bc.BrowserClient.connect(s1["ws_url"], s2["token"])
        check("gateway rejects another session's token", await fails(stolen))

        a = await bc.BrowserClient.connect(s1["ws_url"], s1["token"])
        b = await bc.BrowserClient.connect(s2["ws_url"], s2["token"])
        async with a, b:
            async def loaded() -> dict | None:
                s = await a.snapshot()
                return s if s["elements"] else None

            snap = await until(loaded) or await a.snapshot()
            check("initial url opened", "example.com" in snap["url"], [e["name"] for e in snap["elements"]])

            await a.evaluate("document.cookie='secret=1'; 1")
            await b.goto("https://example.com")
            check("sessions isolated", "secret" not in (await b.evaluate("document.cookie") or ""))

            await a.click(ref=snap["elements"][0]["ref"])
            async def left_example() -> bool:
                return "example.com" not in (await a.evaluate("location.host") or "example.com")

            check("click navigates", await until(left_example))

            check("delete", (await http.delete(url1, headers=right)).status_code == 200)
            await asyncio.sleep(3)
            check("session gone", (await http.get(url1)).status_code == 404)
            check("closed session's browser is gone", await fails(a.evaluate("1")))
            check("other session unaffected", await b.evaluate("1+1") == 2)
        await http.delete(f"{API}/{s2['session_id']}", headers={"Authorization": f"Bearer {s2['token']}"})


asyncio.run(asyncio.wait_for(main(), 400))
print("RESULT", "OK" if all(results) else "FAILED", f"{sum(results)}/{len(results)}")
sys.exit(0 if all(results) else 1)
