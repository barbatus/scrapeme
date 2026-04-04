"""LLM-based data extraction agent with batch support."""

from __future__ import annotations

import contextlib
import json
import logging
import uuid
from dataclasses import dataclass
from decimal import Decimal
from enum import Enum
from textwrap import dedent
from time import monotonic
from typing import Any, cast

from pydantic import BaseModel, Field, create_model
from pydantic_ai import Agent
from pydantic_ai.messages import ModelResponse

from app.metrics import observe_llm_request
from app.pipeline.agents.prompts.renderer import render_prompt
from app.pipeline.llm import (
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
        parts = [f"# PAGE {i + 1}:\n{page.markdown}" for i, page in enumerate(self.pages)]
        return "\n---\n".join(parts)

    @property
    def urls(self) -> list[str]:
        return [p.url for p in self.pages]


def compute_extraction_batches(
    scraped_content: dict[str, str],
    models: list[ModelEnum],
    truncate: bool = False,
) -> list[ExtractionBatch]:
    """Split scraped content into token-bounded batches for LLM extraction."""
    model_key = models[0]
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


_PRIMITIVE_MAP: dict[str, type] = {
    "string": str,
    "number": float,
    "integer": int,
    "boolean": bool,
}


def _json_schema_to_type(prop: dict[str, Any], name_hint: str = "Nested") -> type:
    """Recursively convert a JSON Schema property to a Python type."""
    json_type = prop.get("type", "string")

    if "enum" in prop:
        members = {str(v): v for v in prop["enum"]}
        return cast(type, Enum(f"{name_hint}Enum", members))

    if json_type in _PRIMITIVE_MAP:
        return _PRIMITIVE_MAP[json_type]

    if json_type == "array":
        items = prop.get("items", {})
        item_type = _json_schema_to_type(items, f"{name_hint}Item")
        return list[item_type]  # type: ignore[valid-type]

    if json_type == "object" and "properties" in prop:
        return _json_schema_to_model(prop, name_hint)

    return Any


def _json_schema_to_model(schema: dict[str, Any], name: str = "DynamicModel") -> type[BaseModel]:
    """Convert a JSON Schema object definition to a pydantic model."""

    fields: dict[str, Any] = {}
    required = set(schema.get("required", []))

    for field_name, prop in schema.get("properties", {}).items():
        field_type = _json_schema_to_type(prop, field_name.title().replace("_", ""))
        desc = prop.get("description", "")
        if field_name in required:
            fields[field_name] = (field_type, Field(description=desc))
        else:
            fields[field_name] = (field_type | None, Field(None, description=desc))

    return create_model(f"{name}_{uuid.uuid4()}", **fields)


def build_output_type(schema: dict[str, Any] | None) -> type[BaseModel]:
    """Dynamically build a typed output model from the user's JSON schema."""
    if schema and schema.get("properties"):
        TypedResult = _json_schema_to_model(schema, "ExtractResult")

        class TypedPageExtraction(BaseModel):
            result: TypedResult | None = Field(  # type: ignore[valid-type]
                description="Extracted data for this page, null if not found",
            )

        class TypedBatchOutput(BaseModel):
            pages: list[TypedPageExtraction] = Field(
                description="List of per-page extraction results, one per input page",
            )

        return TypedBatchOutput
    return BatchExtractionOutput


async def extract_batch(
    batch: ExtractionBatch,
    prompt: str,
    models: list[ModelEnum],
    schema: dict[str, Any] | None = None,
) -> tuple[list[PageExtraction], TaskUsage]:
    """Extract structured data from a batch of pages using an LLM agent.

    The LLM receives combined content of multiple pages and returns a typed list of per-page extractions.
    """
    model = build_model(models)
    first_model = models[0]

    schema_str = json.dumps(schema, indent=2) if schema else ""
    system_prompt = render_prompt("extractor.j2", schema=schema_str)

    user_message = dedent(f"""\
        Here is the scraped content from {len(batch.pages)} pages.
        Each page is separated by --- and starts with a header: # PAGE N:

        <content>
        {batch}
        </content>

        Extract from each page according to this instruction:
        {prompt}""")

    output_type = build_output_type(schema)

    agent: Agent[None, BaseModel] = Agent(
        model,
        system_prompt=system_prompt,
        output_type=output_type,
    )

    start = monotonic()
    success = True
    try:
        result = await agent.run(user_message)
        raw_output = result.output
        # Convert dynamic typed output back to PageExtraction list
        pages_data = raw_output.model_dump()["pages"]
        extractions = [PageExtraction(result=p["result"] if p.get("result") is not None else None) for p in pages_data]
    except Exception:
        success = False
        observe_llm_request(str(first_model), monotonic() - start, success=False)
        raise

    elapsed = monotonic() - start
    observe_llm_request(str(first_model), elapsed, success=success)

    vendor_cost = Decimal(0)
    for msg in result.all_messages():
        if not isinstance(msg, ModelResponse):
            continue
        if msg.provider_details:
            c = msg.provider_details.get("cost", 0)
            if c:
                vendor_cost += Decimal(str(c))
                continue
        with contextlib.suppress(Exception):
            vendor_cost += Decimal(str(msg.cost().total_price))

    usage = TaskUsage(
        input_tokens=result.usage().input_tokens or 0,
        output_tokens=result.usage().output_tokens or 0,
        requests=1,
        model_name=str(first_model),
        vendor_cost=vendor_cost,
    )

    return extractions, usage
