"""API request/response schemas with model validation."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from app.pipeline.llm import ModelEnum


class ScrapeRequest(BaseModel):
    url: str = Field(..., description="URL to scrape")
    models: list[ModelEnum] | None = Field(None, description="LLM models to use")
    prompt: str | None = Field(None, description="Extraction prompt")
    schema_: dict[str, Any] | None = Field(None, alias="schema", description="JSON schema for structured output")
    use_proxy: bool = Field(False, description="Use proxy for scraping")

    model_config = {"populate_by_name": True}


class ScrapeBulkRequest(BaseModel):
    urls: list[str] = Field(..., description="URLs to scrape", min_length=1, max_length=100)
    models: list[ModelEnum] | None = Field(None, description="LLM models to use")
    prompt: str | None = Field(None, description="Extraction prompt")
    schema_: dict[str, Any] | None = Field(None, alias="schema", description="JSON schema for structured output")
    use_proxy: bool = Field(False, description="Use proxy for scraping")

    model_config = {"populate_by_name": True}


class ScrapeResponse(BaseModel):
    success: bool
    data: dict[str, Any] | None = None
    error: str | None = None


class ScrapeBulkResponse(BaseModel):
    execution_id: str
    status: str = "pending"
    message: str = "Scrape job queued"


class ExecutionStatusResponse(BaseModel):
    execution_id: str
    status: str
    current_node: str | None = None
    current_node_progress: int = 0
    result: dict[str, Any] | None = None
    error: str | None = None
    elapsed_secs: float | None = None
