"""API request/response schemas with model validation."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field, model_validator

from app.db.models import ScrapeResult
from app.pipeline.llm import ModelEnum


class ScrapeRequest(BaseModel):
    urls: list[str] = Field(default_factory=list, description="URLs to scrape", max_length=100)
    search: str | None = Field(None, description="Web search query (searches Google, falls back to Bing)")
    search_limit: int = Field(3, description="Number of search results to scrape", ge=1, le=20)
    models: list[ModelEnum] | None = Field(None, description="LLM models to use")
    prompt: str | None = Field(None, description="Extraction prompt")
    schema_: dict[str, Any] | None = Field(None, alias="schema", description="JSON schema for structured output")
    use_proxy: bool = Field(False, description="Use proxy for scraping")
    use_cache: bool = Field(True, description="Use cached scrape results for URLs")
    is_async: bool = Field(False, alias="async", description="Return immediately with execution ID")

    model_config = {"populate_by_name": True}

    @model_validator(mode="after")
    def _require_urls_or_search(self) -> ScrapeRequest:
        if not self.urls and not self.search:
            msg = "Either 'urls' or 'search' must be provided"
            raise ValueError(msg)
        return self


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
