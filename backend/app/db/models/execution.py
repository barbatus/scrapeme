"""Execution ORM model for tracking scrape/extract pipeline runs."""

from __future__ import annotations

import enum

from sqlalchemy import Column, DateTime, Enum, Index, Integer, Numeric, String, Text
from sqlalchemy.dialects.postgresql import JSONB

from app.db.base import ORMBase, TimestampMixin, UUIDMixin


class GraphType(str, enum.Enum):
    SCRAPE = "scrape"
    SCRAPE_BULK = "scrape_bulk"


class ExecutionStatus(str, enum.Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    TIMEOUT = "timeout"


class Execution(ORMBase, UUIDMixin, TimestampMixin):
    __tablename__ = "executions"

    graph_type: Column[GraphType] = Column(Enum(GraphType), nullable=False)
    status: Column[ExecutionStatus] = Column(Enum(ExecutionStatus), nullable=False, default=ExecutionStatus.PENDING)
    started_at = Column(DateTime(timezone=True), nullable=True)
    ended_at = Column(DateTime(timezone=True), nullable=True)

    state_json = Column(JSONB, nullable=True)
    current_node = Column(String(255), nullable=True)
    current_node_progress = Column(Integer, default=0)

    urls = Column(JSONB, nullable=False)
    prompt = Column(Text, nullable=True)
    schema_json = Column(JSONB, nullable=True)
    models = Column(JSONB, nullable=True)

    result = Column(JSONB, nullable=True)
    error = Column(Text, nullable=True)

    details = Column(JSONB, nullable=True)
    elapsed_secs = Column(Numeric, nullable=True)

    __table_args__ = (
        Index("ix_executions_status", "status"),
        Index("ix_executions_graph_type_status", "graph_type", "status"),
    )
