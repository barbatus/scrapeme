"""Browser agent: tool calls reach the browser, results reach the model."""

from __future__ import annotations

from typing import Any

from pydantic_ai import BinaryContent
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart, ToolCallPart, ToolReturnPart, UserPromptPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from app.pipeline.agents.browser import render_snapshot, run_browser_task
from app.services.browser_client import CDPError

SNAPSHOT = {
    "url": "https://shop.test/",
    "title": "Shop",
    "elements": [
        {"ref": 1, "tag": "input", "type": "search", "role": "", "name": "Search"},
        {"ref": 2, "tag": "button", "type": "", "role": "", "name": "Go"},
        {"ref": 3, "tag": "div", "type": "", "role": "link", "name": "Cart"},
    ],
}


class FakeBrowser:
    def __init__(self) -> None:
        self.calls: list[tuple[Any, ...]] = []

    async def goto(self, url: str, timeout: float = 30) -> None:
        self.calls.append(("goto", url))

    async def snapshot(self, screenshot: bool = False) -> dict[str, Any]:
        if screenshot:
            return {**SNAPSHOT, "viewport": {"width": 800, "height": 600}, "screenshot": "/9j/aW1n"}
        return SNAPSHOT

    async def click(self, ref: int | None = None, x: float | None = None, y: float | None = None) -> None:
        if ref == 9:
            raise CDPError("unknown ref 9: take a new snapshot")
        self.calls.append(("click", ref) if ref is not None else ("click_at", x, y))

    async def type(self, text: str) -> None:
        self.calls.append(("type", text))

    async def evaluate(self, expression: str) -> str:
        if "scrollBy" in expression:
            self.calls.append(("scroll", expression))
        return "Laptop — 999 EUR"


def test_render_snapshot() -> None:
    assert render_snapshot(SNAPSHOT) == (
        'URL: https://shop.test/\nTitle: Shop\n[1] input[search] "Search"\n[2] button "Go"\n[3] link "Cart"'
    )


async def test_agent_drives_browser(monkeypatch: Any) -> None:
    monkeypatch.setattr("app.pipeline.agents.browser.SETTLE_SECONDS", 0)
    script = [
        ToolCallPart("goto", {"url": "https://shop.test/"}),
        ToolCallPart("click", {"ref": 9}),  # stale ref: the model must get the error back
        ToolCallPart("type_text", {"ref": 1, "text": "laptop"}),
        ToolCallPart("click", {"ref": 2}),
        ToolCallPart("scroll", {"pixels": 400}),
        ToolCallPart("screenshot", {}),
        ToolCallPart("click_at", {"x": 120, "y": 340}),
        ToolCallPart("read_page", {}),
        TextPart("999 EUR"),
    ]
    seen: list[str] = []

    images: list[BinaryContent] = []

    def model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        for part in messages[-1].parts:
            if isinstance(part, UserPromptPart) and not isinstance(part.content, str):
                images.extend(c for c in part.content if isinstance(c, BinaryContent))
            if isinstance(part, ToolReturnPart):
                seen.append(str(part.content))
            elif part.part_kind == "retry-prompt":
                seen.append(f"RETRY {part.content}")
        return ModelResponse(parts=[script.pop(0)])

    browser = FakeBrowser()
    answer = await run_browser_task("price of a laptop", browser, model=FunctionModel(model))  # type: ignore[arg-type]

    assert answer == "999 EUR"
    assert browser.calls == [
        ("goto", "https://shop.test/"),
        ("click", 1),
        ("type", "laptop"),
        ("click", 2),
        ("scroll", "window.scrollBy(0, 400); 1"),
        ("click_at", 120, 340),
    ]
    # The screenshot reaches the model as an image, with its size in words.
    assert [i.media_type for i in images] == ["image/jpeg"]
    assert any("800x600" in s for s in seen)
    assert '[2] button "Go"' in seen[0]  # goto returned the element list
    assert seen[1].startswith("RETRY unknown ref 9") and "[1] input" in seen[1]
    assert seen[-1] == "Laptop — 999 EUR"
