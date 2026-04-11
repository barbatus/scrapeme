"""Execution ORM model for tracking scrape/extract pipeline runs."""

from __future__ import annotations

import enum
from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel
from sqlalchemy import DateTime, Index, Integer, Numeric, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import ORMBase, TimestampMixin, UUIDMixin
from app.db.types import PydanticType
from app.pipeline.llm import ModelEnum
from app.pipeline.usage import AIUsageStats


class ExecutionRequest(BaseModel):
    models: list[ModelEnum] | None = None
    use_proxy: bool = False
    block_images: bool = True
    block_styles: bool = False
    block_media: bool = True
    use_cache: bool = False
    html: bool = False
    search: str | None = None
    search_limit: int = 3


class ExecutionDetails(BaseModel):
    ai_usage: AIUsageStats | None = None


class ChallengeType(str, enum.Enum):
    CLOUDFLARE = "cloudflare"
    DATADOME = "datadome"
    PRESS_AND_HOLD = "press_and_hold"
    RECAPTCHA_V2 = "recaptcha_v2"
    RECAPTCHA_V2_ENTERPRISE = "recaptcha_v2_enterprise"
    HCAPTCHA = "hcaptcha"


class ChallengeStatus(str, enum.Enum):
    SOLVED = "solved"
    FAILED = "failed"


class ChallengeProvider(str, enum.Enum):
    CAPSOLVER = "capsolver"
    TWOCAPTCHA = "2captcha"


class ChallengeResultItem(BaseModel):
    challenge_type: ChallengeType
    status: ChallengeStatus
    provider: ChallengeProvider | None = None


class ScrapeItemStats(BaseModel):
    scrape_duration_sec: float | None = None
    batch_duration_sec: float | None = None
    extraction_duration_sec: float | None = None
    proxy_used: bool = False
    headless_used: bool = True
    stealth_used: bool = False
    from_cached: bool = False
    attempts: int = 0
    traffic_bytes: int = 0
    challenges: list[ChallengeResultItem] = []

    @property
    def captcha_solved(self) -> bool:
        return any(c.status == ChallengeStatus.SOLVED for c in self.challenges)


class ScrapeResponseItem(BaseModel):
    url: str
    markdown: str | None = None
    extraction: dict[str, Any] | str | None = None
    error: str | None = None
    stats: ScrapeItemStats | None = None


class SearchStats(BaseModel):
    engine: str
    url: str | None = None
    duration_sec: float | None = None
    proxy_used: bool = False
    stealth_used: bool = False
    captcha_solved: bool = False
    traffic_bytes: int = 0


class ScrapeResult(BaseModel):
    search: list[ScrapeResponseItem] | None = None
    scrapes: list[ScrapeResponseItem]
    search_stats: list[SearchStats] = []
    search_engine_used: SearchStats | None = None
    ai_usage: AIUsageStats | None = None


class GraphType(str, enum.Enum):
    SCRAPE = "scrape"


class ExecutionStatus(str, enum.Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    TIMEOUT = "timeout"


class Execution(ORMBase, UUIDMixin, TimestampMixin):
    __tablename__ = "executions"

    graph_type: Mapped[GraphType] = mapped_column(String(50), nullable=False)
    status: Mapped[ExecutionStatus] = mapped_column(String(50), nullable=False, default=ExecutionStatus.PENDING)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    state_json: Mapped[dict[str, object] | None] = mapped_column(JSONB, nullable=True)
    current_node: Mapped[str | None] = mapped_column(String(255), nullable=True)
    current_node_progress: Mapped[int] = mapped_column(Integer, default=0)
    progress: Mapped[int] = mapped_column(Integer, default=0)

    urls: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    prompt: Mapped[str | None] = mapped_column(Text, nullable=True)
    schema_json: Mapped[dict[str, object] | None] = mapped_column(JSONB, nullable=True)

    request: Mapped[ExecutionRequest] = mapped_column(PydanticType(ExecutionRequest), nullable=False)
    details: Mapped[ExecutionDetails | None] = mapped_column(PydanticType(ExecutionDetails), nullable=True)

    result: Mapped[ScrapeResult | None] = mapped_column(PydanticType(ScrapeResult), nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)

    elapsed_secs: Mapped[Decimal | None] = mapped_column(Numeric, nullable=True)

    __table_args__ = (
        Index("ix_executions_status", "status"),
        Index("ix_executions_graph_type_status", "graph_type", "status"),
        Index("ix_executions_state_json_gin", "state_json", postgresql_using="gin"),
        Index("ix_executions_result_gin", "result", postgresql_using="gin"),
    )
