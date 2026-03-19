"""API request/response schemas with model validation."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from app.db.models import ScrapeResult
from app.pipeline.llm import ModelEnum


class ScrapeRequest(BaseModel):
    urls: list[str] = Field(..., description="URLs to scrape", min_length=1, max_length=100)
    models: list[ModelEnum] | None = Field(None, description="LLM models to use")
    prompt: str | None = Field(None, description="Extraction prompt")
    schema_: dict[str, Any] | None = Field(None, alias="schema", description="JSON schema for structured output")
    use_proxy: bool = Field(False, description="Use proxy for scraping")
    use_cache: bool = Field(True, description="Use cached scrape results for URLs")
    is_async: bool = Field(False, alias="async", description="Return immediately with execution ID")

    model_config = {"populate_by_name": True}


class ScrapeResponse(BaseModel):
    execution_id: str
    data: ScrapeResult | None = None
    error: str | None = None


class ExecutionStatusResponse(BaseModel):
    execution_id: str
    status: str
    current_node: str | None = None
    current_node_progress: int = 0
    result: ScrapeResult | None = None
    error: str | None = None
    elapsed_secs: float | None = None
