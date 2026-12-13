"""Database engine and session management.

SQLAlchemy's async engine holds a pool of connections to Neon. Each request
borrows a session from that pool and returns it when finished.
"""

from __future__ import annotations

import ssl
from collections.abc import AsyncIterator
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from config import settings


def _split_ssl_params(url: str) -> tuple[str, bool]:
    """Strip libpq-style SSL options out of the connection URL.

    Neon hands out URLs containing `sslmode=require` and usually
    `channel_binding=require`. Those are psycopg conventions; asyncpg does not
    recognise them and raises a TypeError about unexpected keyword arguments.
    asyncpg takes an SSL context separately instead, so remove them here and
    report whether SSL was asked for.
    """
    parsed = urlparse(url)
    params = dict(parse_qsl(parsed.query))

    sslmode = params.pop("sslmode", None)
    params.pop("channel_binding", None)

    cleaned = urlunparse(parsed._replace(query=urlencode(params)))
    wants_ssl = sslmode not in (None, "disable", "allow", "prefer")
    return cleaned, wants_ssl


DATABASE_URL, _WANTS_SSL = _split_ssl_params(settings.database_url)

connect_args: dict[str, object] = {}
if _WANTS_SSL:
    connect_args["ssl"] = ssl.create_default_context()

engine = create_async_engine(
    DATABASE_URL,
    connect_args=connect_args,
    echo=False,          # set True to log every SQL statement while debugging
    pool_pre_ping=True,  # Neon closes idle connections; this checks before use
    pool_size=5,
    max_overflow=5,
)

SessionLocal = async_sessionmaker(engine, expire_on_commit=False)


class Base(DeclarativeBase):
    """Parent class for every table model."""


async def get_session() -> AsyncIterator[AsyncSession]:
    """FastAPI dependency: yields a session and closes it afterwards."""
    async with SessionLocal() as session:
        yield session


async def init_db() -> None:
    """Create any missing tables.

    Fine while the schema is still moving. Alembic migrations take over on
    Day 4, once the memory tables settle.
    """
    import models  # noqa: F401  — registers the models on Base.metadata

    async with engine.begin() as conn:
        # Memories need the pgvector extension. Extensions are switched on
        # per database, so do it here rather than relying on a one-time
        # manual step. IF NOT EXISTS makes it harmless when already on.
        if conn.dialect.name == "postgresql":
            await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        await conn.run_sync(Base.metadata.create_all)
