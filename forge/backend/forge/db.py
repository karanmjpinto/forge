"""Async SQLAlchemy engine and session factory for Forge Postgres.

The backend connects as the least-privilege ``forge_app`` role (see
``docker/postgres/init.sql``). All knowledge-graph entities live in the
single ``public`` schema of the Forge Postgres database on port 5433.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from forge.config import settings

# NullPool avoids reusing connections across different event loops (important
# for TestClient-based tests, where each test may run on a fresh loop). For
# production, a normal QueuePool would be fine, but Forge's API is
# request-scoped so the overhead of a fresh connection per session is small.
engine = create_async_engine(
    settings.database_url,
    pool_pre_ping=True,
    poolclass=NullPool,
)

SessionLocal = async_sessionmaker(
    bind=engine,
    expire_on_commit=False,
    class_=AsyncSession,
)


async def get_session() -> AsyncGenerator[AsyncSession, None]:
    """FastAPI dependency that yields a scoped async session."""
    async with SessionLocal() as session:
        yield session


def get_session_factory(eng: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    """Return a session factory bound to the given engine.

    Used by Temporal activities which need their own sessions outside
    the FastAPI request lifecycle.
    """
    return async_sessionmaker(
        bind=eng,
        expire_on_commit=False,
        class_=AsyncSession,
    )
