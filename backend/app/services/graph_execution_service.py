"""Service layer for graph execution state persistence."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import select, update

from app.db import close_sync_session, get_sync_session
from app.db.models import Execution, ExecutionDetails, ExecutionRequest, ExecutionStatus, GraphType, ScrapeResult
from app.pipeline.llm import ModelEnum

logger = logging.getLogger(__name__)


class GraphExecutionService:
    def create(
        self,
        execution_id: UUID,
        graph_type: GraphType,
        *,
        urls: list[str],
        prompt: str | None = None,
        schema_json: dict[str, object] | None = None,
        models: list[ModelEnum] | None = None,
        use_proxy: bool = False,
        block_images: bool = True,
        block_styles: bool = False,
        block_media: bool = True,
        use_cache: bool = False,
        html: bool = False,
        search: str | None = None,
        search_limit: int = 3,
    ) -> UUID:
        """Create a new execution record and return its ID."""
        session = get_sync_session()
        try:
            request = ExecutionRequest(
                models=models,
                use_proxy=use_proxy,
                block_images=block_images,
                block_styles=block_styles,
                block_media=block_media,
                use_cache=use_cache,
                html=html,
                search=search,
                search_limit=search_limit,
            )
            execution = Execution(
                id=execution_id,
                graph_type=graph_type,
                status=ExecutionStatus.PENDING,
                urls=urls,
                prompt=prompt,
                schema_json=schema_json,
                request=request,
            )
            session.add(execution)
            session.commit()
            return execution_id
        except Exception:
            session.rollback()
            raise
        finally:
            close_sync_session()

    def save_state(
        self,
        execution_id: str,
        state_json: dict[str, object],
        *,
        current_node: str,
        current_node_progress: int,
        progress: int = 0,
    ) -> None:
        """Persist graph state between ticks."""
        session = get_sync_session()
        try:
            session.execute(
                update(Execution)
                .where(Execution.id == execution_id)
                .values(
                    state_json=state_json,
                    current_node=current_node,
                    current_node_progress=current_node_progress,
                    progress=progress,
                )
            )
            session.commit()
        finally:
            close_sync_session()

    def load_state(self, execution_id: str) -> tuple[dict[str, object], str | None]:
        """Load state_json and current_node for an execution."""
        session = get_sync_session()
        try:
            stmt = select(Execution.state_json, Execution.current_node).where(Execution.id == execution_id)
            row = session.execute(stmt).one_or_none()
            if row is None:
                raise ValueError(f"Execution {execution_id} not found")
            return row[0], row[1]
        finally:
            close_sync_session()

    def get(self, execution_id: str) -> Execution:
        """Fetch a full execution record."""
        session = get_sync_session()
        try:
            execution = session.get(Execution, execution_id)
            if execution is None:
                raise ValueError(f"Execution {execution_id} not found")
            return execution
        finally:
            close_sync_session()

    def get_status(self, execution_id: str) -> str | None:
        """Check execution status."""
        session = get_sync_session()
        try:
            stmt = select(Execution.status).where(Execution.id == execution_id)
            return session.execute(stmt).scalar_one_or_none()
        finally:
            close_sync_session()

    def get_started_at(self, execution_id: str) -> datetime | None:
        """Return the started_at timestamp for an execution."""
        session = get_sync_session()
        try:
            stmt = select(Execution.started_at).where(Execution.id == execution_id)
            return session.execute(stmt).scalar_one_or_none()
        finally:
            close_sync_session()

    def start(self, execution_id: str, state_json: dict[str, object], current_node: str) -> None:
        """Mark execution as running and persist initial state."""
        session = get_sync_session()
        try:
            session.execute(
                update(Execution)
                .where(Execution.id == execution_id)
                .values(
                    status=ExecutionStatus.RUNNING,
                    started_at=datetime.now(UTC),
                    state_json=state_json,
                    current_node=current_node,
                )
            )
            session.commit()
        finally:
            close_sync_session()

    def complete(
        self,
        execution_id: str,
        *,
        result: ScrapeResult | None = None,
        details: ExecutionDetails | None = None,
        elapsed_sec: float | None = None,
    ) -> None:
        """Mark execution as completed."""
        session = get_sync_session()
        try:
            session.execute(
                update(Execution)
                .where(Execution.id == execution_id)
                .values(
                    status=ExecutionStatus.COMPLETED,
                    ended_at=datetime.now(UTC),
                    result=result,
                    details=details,
                    elapsed_secs=elapsed_sec,
                    current_node="End",
                    current_node_progress=100,
                )
            )
            session.commit()
        finally:
            close_sync_session()

    def fail(self, execution_id: str, error_message: str) -> None:
        """Mark execution as failed."""
        now = datetime.now(UTC)
        started_at = self.get_started_at(execution_id)
        elapsed_secs = round((now - started_at).total_seconds(), 2) if started_at else None

        session = get_sync_session()
        try:
            session.execute(
                update(Execution)
                .where(Execution.id == execution_id)
                .values(
                    status=ExecutionStatus.FAILED,
                    ended_at=now,
                    error=error_message,
                    elapsed_secs=elapsed_secs,
                )
            )
            session.commit()
        finally:
            close_sync_session()

    def list_stale_running(self, stale_seconds: int = 120) -> list[Execution]:
        """Return running executions whose updated_at is older than stale_seconds."""
        cutoff = datetime.now(UTC) - timedelta(seconds=stale_seconds)
        session = get_sync_session()
        try:
            stmt = (
                select(Execution)
                .where(Execution.status == ExecutionStatus.RUNNING)
                .where(Execution.updated_at < cutoff)
            )
            return list(session.execute(stmt).scalars().all())
        finally:
            close_sync_session()


graph_execution_service = GraphExecutionService()
