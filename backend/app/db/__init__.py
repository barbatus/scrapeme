import contextlib
from collections.abc import AsyncGenerator
from contextvars import ContextVar

from sqlalchemy import create_engine
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import Session, sessionmaker

from app.settings import settings

_connect_args = {}
if settings.app_db_ssl:
    _connect_args["ssl"] = "require"

async_engine = create_async_engine(
    settings.async_database_url,
    pool_size=settings.app_db_pool_size,
    max_overflow=settings.app_db_pool_size * 2,
    pool_timeout=60,
    connect_args=_connect_args,
)

sync_engine = create_engine(
    settings.database_url,
    pool_size=10,
    pool_recycle=300,
)

AsyncSessionLocal = async_sessionmaker(async_engine, class_=AsyncSession, expire_on_commit=False)
SyncSessionLocal = sessionmaker(sync_engine, class_=Session, expire_on_commit=False)

_session_context: ContextVar[Session | None] = ContextVar("_session_context", default=None)


@contextlib.asynccontextmanager
async def get_async_session() -> AsyncGenerator[AsyncSession, None]:
    async with AsyncSessionLocal() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


def get_sync_session() -> Session:
    session = _session_context.get()
    if session is not None:
        return session
    session = SyncSessionLocal()
    _session_context.set(session)
    return session


def close_sync_session() -> None:
    session = _session_context.get()
    if session is not None:
        session.close()
        _session_context.set(None)
