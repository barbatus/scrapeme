"""Shared fixtures: PostgreSQL testcontainer + Celery eager mode."""

from __future__ import annotations

import os
from collections.abc import AsyncGenerator, Generator
from unittest.mock import patch

import nest_asyncio
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from testcontainers.postgres import PostgresContainer

os.environ.setdefault("TESTCONTAINERS_RYUK_DISABLED", "true")

from app.db.base import ORMBase
from app.db.models import Execution  # noqa: F401 — register model before create_all

nest_asyncio.apply()


@pytest.fixture(scope="session")
def postgres_container() -> Generator[PostgresContainer, None, None]:
    with PostgresContainer("postgres:16-alpine") as pg:
        yield pg


@pytest.fixture(scope="session")
def sync_engine(postgres_container: PostgresContainer):
    url = postgres_container.get_connection_url()
    engine = create_engine(url)
    ORMBase.metadata.create_all(engine)
    return engine


@pytest.fixture(scope="session")
def sync_session_factory(sync_engine):
    return sessionmaker(sync_engine, class_=Session, expire_on_commit=False)


@pytest.fixture(autouse=True)
def _patch_db(sync_engine, sync_session_factory):
    """Redirect all DB access to the testcontainer."""
    with (
        patch("app.db.sync_engine", sync_engine),
        patch("app.db.SyncSessionLocal", sync_session_factory),
    ):
        yield


@pytest.fixture(autouse=True)
def _celery_eager():
    """Run all Celery tasks in-process (no broker needed)."""
    from app.pipeline.worker import agents_app, scraper_app

    eager_conf = {
        "task_always_eager": True,
        "task_eager_propagates": True,
        "task_store_eager_result": True,
        "result_backend": "cache+memory://",
    }
    scraper_app.conf.update(**eager_conf)
    agents_app.conf.update(**eager_conf)
    yield
    restore_conf = {
        "task_always_eager": False,
        "task_eager_propagates": False,
        "task_store_eager_result": False,
        "result_backend": "rpc://",
    }
    scraper_app.conf.update(**restore_conf)
    agents_app.conf.update(**restore_conf)


@pytest.fixture(autouse=True)
def _bypass_pubsub():
    async def _wait_for_result(execution_id: str):
        from app.services.execution_service import BrokerResult, get_execution

        execution = get_execution(execution_id)
        if execution and execution.result:
            from app.db.models import ExecutionStatus
            return BrokerResult(result=execution.result, status=ExecutionStatus.COMPLETED, progress=100)
        raise RuntimeError(f"Execution {execution_id} has no result (status={getattr(execution, 'status', None)})")

    with (
        patch("app.api.router.wait_for_result", side_effect=_wait_for_result),
        patch("app.pipeline.orchestrator.publish_result"),
        patch("app.pipeline.orchestrator.publish_progress"),
    ):
        yield


@pytest.fixture()
async def client() -> AsyncGenerator[AsyncClient, None]:
    from app.server import app

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac
