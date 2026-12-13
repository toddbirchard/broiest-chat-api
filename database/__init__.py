"""Async, read-only SQLAlchemy engine for the `chat` table."""

import os
import re
import ssl
from typing import Optional

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool

from config import Settings, settings


def _ssl_context(pem: Optional[str]) -> Optional[ssl.SSLContext]:
    """Build an SSL context trusting the database CA (inline PEM text or a path to a PEM file)."""
    if not pem:
        return None
    if "BEGIN CERTIFICATE" in pem:
        return ssl.create_default_context(cadata=pem.replace("\\n", "\n"))
    if os.path.isfile(pem):
        return ssl.create_default_context(cafile=pem)
    raise ValueError("SQLALCHEMY_DATABASE_PEM is neither PEM text nor a readable file path.")


def build_engine(config: Settings) -> AsyncEngine:
    """Create the async engine: pooled aiomysql against MySQL, or a shared in-memory SQLite for tests."""
    uri = config.SQLALCHEMY_DATABASE_URI
    if uri.startswith("sqlite"):
        return create_async_engine(uri, poolclass=StaticPool, connect_args={"check_same_thread": False}, echo=False)

    uri = re.sub(r"^mysql(\+\w+)?://", "mysql+aiomysql://", uri.rstrip("/"))
    if config.SQLALCHEMY_DATABASE_NAME:
        uri = f"{uri}/{config.SQLALCHEMY_DATABASE_NAME}"
    connect_args: dict[str, object] = {"charset": "utf8mb4"}
    ctx = _ssl_context(config.SQLALCHEMY_DATABASE_PEM)
    if ctx is not None:
        connect_args["ssl"] = ctx
    return create_async_engine(
        uri,
        connect_args=connect_args,
        pool_size=config.DB_POOL_SIZE,
        max_overflow=config.DB_MAX_OVERFLOW,
        pool_recycle=config.DB_POOL_RECYCLE,
        pool_pre_ping=True,
        echo=False,
    )


engine: AsyncEngine = build_engine(settings)
async_session = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


async def close_db() -> None:
    """Dispose of pooled connections on shutdown."""
    await engine.dispose()
