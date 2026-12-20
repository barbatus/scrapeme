"""Run the browser agent locally against a remote browser session.

    poetry run python scripts/browser_agent_demo.py \
        --api http://scrapeme-staging-api.46.225.45.157.sslip.io \
        --url https://allegro.pl --proxy-country PL \
        "Accept the cookie banner, then search for iphone 18 pro max and list the first 5 results with prices."

Creates a session through the scrapeme API, connects to it through the CDP
gateway, runs the agent (LLM from your local .env), prints every tool call,
saves the final screenshot, and closes the session.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).parent.parent))

from pydantic_ai.messages import ToolCallPart  # noqa: E402
from pydantic_ai.usage import UsageLimits  # noqa: E402

from app.pipeline.agents.browser import MAX_STEPS, browser_agent  # noqa: E402
from app.pipeline.llm import build_model  # noqa: E402
from app.services.browser_client import BrowserClient  # noqa: E402


async def main(api: str, url: str, task: str, screenshot_path: Path, country: str | None) -> None:
    sessions = f"{api}/api/v2/sessions"
    async with httpx.AsyncClient(timeout=120) as http:
        resp = await http.post(sessions, json={"url": url, "proxy_country": country})
        resp.raise_for_status()
        session = resp.json()
        print(f"session {session['session_id']} via {session['ws_url']}", flush=True)
        try:
            async with await BrowserClient.connect(session["ws_url"], session["token"]) as browser:
                result = await browser_agent.run(
                    f"The browser is already on {url}.\n\n{task}",
                    deps=browser,
                    model=build_model(),
                    usage_limits=UsageLimits(request_limit=MAX_STEPS),
                )
                for message in result.all_messages():
                    for part in message.parts:
                        if isinstance(part, ToolCallPart):
                            print(f"  tool {part.tool_name}({part.args_as_json_str()})", flush=True)
                print(f"\nANSWER:\n{result.output}\n")
                print(f"usage: {result.usage()}")

                snap = await browser.snapshot(screenshot=True)
                screenshot_path.write_bytes(base64.b64decode(snap["screenshot"]))
                print(f"final page: {snap['url']}\nscreenshot: {screenshot_path}")
        finally:
            auth = {"Authorization": f"Bearer {session['token']}"}
            await http.delete(f"{sessions}/{session['session_id']}", headers=auth)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("task")
    parser.add_argument("--api", default="http://localhost:8000")
    parser.add_argument("--url", default="about:blank")
    parser.add_argument("--screenshot", type=Path, default=Path("browser_agent_final.jpg"))
    parser.add_argument("--proxy-country", help="ISO country code for the proxy exit IP, e.g. PL")
    args = parser.parse_args()
    asyncio.run(main(args.api, args.url, args.task, args.screenshot, args.proxy_country))
