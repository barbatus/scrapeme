"""API request/response schemas with model validation."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from pydantic import BaseModel, Field, model_serializer, model_validator
from pydantic_core.core_schema import SerializerFunctionWrapHandler

from app.db.models import ExecutionStatus
from app.pipeline.llm import ModelEnum


class ScrapeRequest(BaseModel):
    urls: list[str] = Field(default_factory=list, description="URLs to scrape", max_length=100)
    search: str | None = Field(None, description="Web search query (searches Google, falls back to Bing)")
    search_limit: int = Field(3, description="Number of search results to scrape", ge=1, le=20)
    models: list[ModelEnum] | None = Field(None, description="LLM models to use")
    prompt: str | None = Field(None, description="Extraction prompt")
    schema_: dict[str, Any] | None = Field(None, alias="schema", description="JSON schema for structured output")
    use_proxy: bool = Field(False, description="Use proxy for scraping")
    block_images: bool = Field(True, description="Block image loading in browser")
    block_styles: bool = Field(False, description="Block CSS and font loading in browser")
    block_media: bool = Field(True, description="Block media (video/audio) loading in browser")
    use_cache: bool = Field(True, description="Use cached scrape results for URLs")
    html: bool = Field(False, description="Use raw HTML (instead of markdown) for extraction")
    is_async: bool = Field(False, alias="async", description="Return immediately with execution ID")

    model_config = {"populate_by_name": True}

    @model_validator(mode="after")
    def _require_urls_or_search(self) -> ScrapeRequest:
        if not self.urls and not self.search:
            msg = "Either 'urls' or 'search' must be provided"
            raise ValueError(msg)
        return self


class _OmitNullError(BaseModel):
    """Base model that omits `error` from serialized output when it's None."""

    @model_serializer(mode="wrap")
    def _serialize(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        data: dict[str, Any] = handler(self)
        if data.get("error") is None:
            data.pop("error", None)
        return data


class ScrapeResponse(_OmitNullError):
    execution_id: str
    data: ScrapeResultResponse | None = None
    error: str | None = None
    elapsed_sec: float | None = None


class ScrapeItemStatsResponse(BaseModel):
    scrape_duration_sec: float | None = None
    extraction_duration_sec: float | None = None
    proxy_used: bool = False
    stealth_used: bool = False
    from_cached: bool = False
    captcha_solved: bool = False
    traffic_bytes: int = 0


class ScrapeResponseItemResponse(_OmitNullError):
    url: str
    markdown: str | None = None
    extraction: dict[str, Any] | str | None = None
    error: str | None = None
    stats: ScrapeItemStatsResponse | None = None


class AIUsageResponse(BaseModel):
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0


class SearchAttemptResponse(BaseModel):
    engine: str
    duration_sec: float | None = None
    proxy_used: bool = False
    cdp_used: bool = False
    traffic_bytes: int = 0


class SearchStatsResponse(BaseModel):
    engine_used: str | None = None
    duration_sec: float | None = None


class CostResponse(BaseModel):
    scrape_cost: Decimal = Decimal(0)
    ai_cost: Decimal = Decimal(0)
    total_cost: Decimal = Decimal(0)


class ScrapeResultResponse(BaseModel):
    search: list[ScrapeResponseItemResponse] | None = None
    scrapes: list[ScrapeResponseItemResponse]
    search_stats: SearchStatsResponse | None = None
    ai_usage: AIUsageResponse | None = None
    cost: CostResponse | None = None


class ExecutionStatusResponse(_OmitNullError):
    execution_id: str
    status: ExecutionStatus
    progress: int = 0
    result: ScrapeResultResponse | None = None
    error: str | None = None
    elapsed_sec: float | None = None
