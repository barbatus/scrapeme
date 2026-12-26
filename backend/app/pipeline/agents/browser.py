"""Browser agent — lets an LLM drive a remote browser session.

The tools are thin wrappers over BrowserClient (which speaks CDP to the
session). Each action returns the page as a numbered element list, so the
model always acts on the current page.

    session = ...  # POST /api/v2/sessions
    async with await BrowserClient.connect(session["ws_url"], session["token"]) as browser:
        answer = await run_browser_task("Find the price of ...", browser)
"""

from __future__ import annotations

import asyncio
import base64
from typing import Any

from pydantic_ai import Agent, BinaryContent, ModelRetry, RunContext, ToolReturn
from pydantic_ai.models import Model
from pydantic_ai.usage import UsageLimits

from app.pipeline.agents.prompts.renderer import render_prompt
from app.pipeline.llm import build_model
from app.services.browser_client import BrowserClient, CDPError

MAX_STEPS = 40
PAGE_LOAD_TIMEOUT = 90  # seconds; residential proxies make first loads slow
PAGE_TEXT_LIMIT = 8_000  # characters
SETTLE_SECONDS = 1.0

browser_agent: Agent[BrowserClient, str] = Agent(
    deps_type=BrowserClient,
    output_type=str,
    instructions=render_prompt("browser.j2"),
    retries=3,  # per tool: pages that are still loading fail a call or two
)


def render_snapshot(snap: dict[str, Any]) -> str:
    """Turn a Foxbridge snapshot into the compact text the model reads."""
    lines = [f"URL: {snap['url']}", f"Title: {snap['title']}"]
    for el in snap["elements"]:
        kind = el.get("role") or (f"{el['tag']}[{el['type']}]" if el.get("type") else el["tag"])
        lines.append(f'[{el["ref"]}] {kind} "{el["name"]}"')
    if not snap["elements"]:
        lines.append("(no interactive elements)")
    return "\n".join(lines)


async def _page(browser: BrowserClient, settle: bool = False) -> str:
    if settle:
        # shortcut: fixed pause for the page to react; wait on navigation and
        # network events once slow pages make the agent act on stale lists.
        await asyncio.sleep(SETTLE_SECONDS)
    try:
        return render_snapshot(await browser.snapshot())
    except (CDPError, TimeoutError) as e:
        # The page may still be loading or redirecting; let the model look again.
        raise ModelRetry(f"Could not read the page yet ({e}). Try read_page or screenshot.") from e


@browser_agent.tool
async def goto(ctx: RunContext[BrowserClient], url: str) -> str:
    """Open a URL and return the page's interactive elements."""
    try:
        await ctx.deps.goto(url, timeout=PAGE_LOAD_TIMEOUT)
    except (CDPError, TimeoutError) as e:
        raise ModelRetry(f"Could not open {url}: {e}") from e
    return await _page(ctx.deps)


@browser_agent.tool
async def click(ctx: RunContext[BrowserClient], ref: int) -> str:
    """Click the element with this ref and return the page afterwards."""
    try:
        await ctx.deps.click(ref=ref)
    except CDPError as e:
        raise ModelRetry(f"{e}\n\nCurrent page:\n{await _page(ctx.deps)}") from e
    return await _page(ctx.deps, settle=True)


@browser_agent.tool
async def type_text(ctx: RunContext[BrowserClient], ref: int, text: str) -> str:
    """Click the input with this ref, type text into it, and return the page afterwards."""
    try:
        await ctx.deps.click(ref=ref)
        await ctx.deps.type(text)
    except CDPError as e:
        raise ModelRetry(f"{e}\n\nCurrent page:\n{await _page(ctx.deps)}") from e
    return await _page(ctx.deps, settle=True)


@browser_agent.tool
async def screenshot(ctx: RunContext[BrowserClient]) -> ToolReturn:
    """Take a picture of the visible part of the page, for click_at or to see the layout."""
    try:
        snap = await ctx.deps.snapshot(screenshot=True)
    except (CDPError, TimeoutError) as e:
        raise ModelRetry(f"Could not take a screenshot yet: {e}") from e
    size = snap["viewport"]
    return ToolReturn(
        # Verified against Camoufox: the image is the viewport at scale 1, so
        # image pixels are the coordinates click_at takes.
        return_value=f"Screenshot attached: {size['width']}x{size['height']} pixels, origin top-left.",
        content=[BinaryContent(base64.b64decode(snap["screenshot"]), media_type="image/jpeg")],
    )


@browser_agent.tool
async def click_at(ctx: RunContext[BrowserClient], x: int, y: int) -> str:
    """Click a point of the last screenshot (pixels from its top-left) and return the page afterwards."""
    try:
        await ctx.deps.click(x=x, y=y)
    except CDPError as e:
        raise ModelRetry(str(e)) from e
    return await _page(ctx.deps, settle=True)


@browser_agent.tool
async def scroll(ctx: RunContext[BrowserClient], pixels: int) -> str:
    """Scroll the page vertically (positive is down) and return the page afterwards."""
    await ctx.deps.evaluate(f"window.scrollBy(0, {int(pixels)}); 1")
    return await _page(ctx.deps)


@browser_agent.tool
async def read_page(ctx: RunContext[BrowserClient]) -> str:
    """Return the visible text of the current page (truncated)."""
    try:
        text = await ctx.deps.evaluate("document.body ? document.body.innerText : ''")
    except (CDPError, TimeoutError) as e:
        raise ModelRetry(f"Could not read the page yet: {e}") from e
    return str(text or "")[:PAGE_TEXT_LIMIT]


async def run_browser_task(task: str, browser: BrowserClient, model: Model | None = None) -> str:
    """Run the agent on one task in an open browser session; return its answer."""
    result = await browser_agent.run(
        task,
        deps=browser,
        model=model or build_model(),
        usage_limits=UsageLimits(request_limit=MAX_STEPS),
    )
    return result.output
