"""LLM-based data extraction agent with batch support."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from textwrap import dedent
from time import monotonic
from typing import Any

from pydantic import BaseModel, Field
from pydantic_ai import Agent

from app.metrics import observe_llm_request
from app.pipeline.agents.prompts.renderer import render_prompt
from app.pipeline.llm import (
    DEFAULT_MODEL,
    ModelEnum,
    build_model,
    count_tokens,
    get_max_output_tokens,
    truncate_to_tokens,
)
from app.pipeline.usage import TaskUsage

logger = logging.getLogger(__name__)

MAX_CONTENT_TOKENS: int = 5000
MAX_PAGES_PER_BATCH: int = 40


class PageExtraction(BaseModel):
    url: str = Field(description="The exact URL from the page header")
    result: dict[str, Any] | str | None = Field(description="Extracted data for this page")


class BatchExtractionOutput(BaseModel):
    pages: list[PageExtraction] = Field(description="List of per-page extraction results, one per input page")


@dataclass(frozen=True, slots=True)
class PageContent:
    url: str
    markdown: str
    token_count: int


@dataclass(frozen=True, slots=True)
class ExtractionBatch:
    pages: list[PageContent]
    token_count: int
    is_full: bool

    def __str__(self) -> str:
        parts = [f"# PAGE {i + 1}, URL: `{page.url}`:\n{page.markdown}" for i, page in enumerate(self.pages)]
        return "\n---\n".join(parts)

    @property
    def urls(self) -> list[str]:
        return [p.url for p in self.pages]


def compute_extraction_batches(
    scraped_content: dict[str, str],
    models: list[ModelEnum] | None = None,
    truncate: bool = False,
) -> list[ExtractionBatch]:
    """Split scraped content into token-bounded batches for LLM extraction."""
    model_key = models[0] if models else DEFAULT_MODEL
    max_tokens_per_batch = int(get_max_output_tokens(model_key) // 1.5)

    batches: list[ExtractionBatch] = []
    current_pages: list[PageContent] = []
    current_tokens = 0

    for url, markdown in scraped_content.items():
        md = markdown.strip()
        if not md:
            continue

        if truncate:
            md = truncate_to_tokens(md, MAX_CONTENT_TOKENS)
        tok_count = count_tokens(md)

        batch_full = current_tokens + tok_count > max_tokens_per_batch or len(current_pages) >= MAX_PAGES_PER_BATCH
        if batch_full and current_pages:
            batches.append(ExtractionBatch(pages=list(current_pages), token_count=current_tokens, is_full=True))
            current_pages = []
            current_tokens = 0

        current_pages.append(PageContent(url=url, markdown=md, token_count=tok_count))
        current_tokens += tok_count

    if current_pages:
        batches.append(ExtractionBatch(pages=list(current_pages), token_count=current_tokens, is_full=False))

    return batches


async def extract_batch(
    batch: ExtractionBatch,
    prompt: str,
    schema: dict[str, Any] | None = None,
    models: list[ModelEnum] | None = None,
) -> tuple[list[PageExtraction], TaskUsage]:
    """Extract structured data from a batch of pages using an LLM agent.

    The LLM receives combined content of multiple pages and returns a typed list of per-page extractions.
    """
    model = build_model(models)
    first_model = models[0] if models else DEFAULT_MODEL
    model_name = first_model.value if isinstance(first_model, ModelEnum) else first_model

    schema_str = json.dumps(schema, indent=2) if schema else ""
    system_prompt = render_prompt("extractor.j2", schema=schema_str)

    user_message = dedent(f"""\
        Here is the scraped content from {len(batch.pages)} pages.
        Each page is separated by --- and starts with a header: # PAGE N, URL: `<url>`:

        <content>
        {batch}
        </content>

        Extract from each page according to this instruction:
        {prompt}""")

    agent: Agent[None, BatchExtractionOutput] = Agent(
        model,
        system_prompt=system_prompt,
        output_type=BatchExtractionOutput,
    )

    start = monotonic()
    success = True
    try:
        result = await agent.run(user_message)
        output: BatchExtractionOutput = result.output
    except Exception:
        success = False
        observe_llm_request(model_name, monotonic() - start, success=False)
        raise

    elapsed = monotonic() - start
    observe_llm_request(model_name, elapsed, success=success)

    usage = TaskUsage(
        input_tokens=result.usage().input_tokens or 0,
        output_tokens=result.usage().output_tokens or 0,
        requests=1,
        model_name=model_name,
    )

    return output.pages, usage
