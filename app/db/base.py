"""Async SQLAlchemy 2.0 engine, session factory, and declarative Base."""

from __future__ import annotations

import logging

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from app.config import get_settings

logger = logging.getLogger(__name__)


class Base(DeclarativeBase):
    """Base declarative class for all PacerBot ORM models."""


def build_async_engine(database_url: str | None = None) -> AsyncEngine:
    """Create configured AsyncEngine for PostgreSQL (asyncpg) with resilient pool."""
    url = database_url or get_settings().database_url
    return create_async_engine(
        url,
        echo=False,
        pool_pre_ping=True,
        pool_size=10,
        max_overflow=20,
        pool_recycle=1800,
    )


async_engine: AsyncEngine = build_async_engine()

async_session_maker: async_sessionmaker[AsyncSession] = async_sessionmaker(
    bind=async_engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autoflush=False,
)


async def check_db_connection() -> None:
    """Verify PostgreSQL connectivity using SELECT 1 without mutating schema."""
    async with async_engine.connect() as conn:
        result = await conn.execute(text("SELECT 1"))
        value = result.scalar_one()
        if value != 1:
            raise RuntimeError(f"Unexpected DB healthcheck result: {value!r}")
    logger.info("PostgreSQL connection verified successfully (SELECT 1).")
