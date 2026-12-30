"""Database resources: PostgreSQL (source of truth) and MongoDB (AI records)."""

from __future__ import annotations

from collections.abc import AsyncIterator

from pymongo import AsyncMongoClient
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import settings

_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker[AsyncSession] | None = None
_mongo: AsyncMongoClient | None = None


def get_engine() -> AsyncEngine:
    global _engine, _session_factory
    if _engine is None:
        _engine = create_async_engine(
            settings.database_url,
            pool_size=10,
            max_overflow=10,
            pool_pre_ping=True,
            pool_recycle=1800,
        )
        _session_factory = async_sessionmaker(_engine, expire_on_commit=False)
    return _engine


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    get_engine()
    assert _session_factory is not None
    return _session_factory


async def get_db() -> AsyncIterator[AsyncSession]:
    async with get_session_factory()() as session:
        yield session


def get_mongo() -> AsyncMongoClient:
    global _mongo
    if _mongo is None:
        _mongo = AsyncMongoClient(settings.mongodb_url, serverSelectionTimeoutMS=2500)
    return _mongo


def get_mongo_db():
    return get_mongo()[settings.mongodb_database]


async def ping_postgres() -> None:
    from sqlalchemy import text

    async with get_engine().connect() as conn:
        await conn.execute(text("SELECT 1"))


async def ping_mongo() -> None:
    await get_mongo().admin.command("ping")


async def close_databases() -> None:
    global _engine, _session_factory, _mongo
    if _engine is not None:
        await _engine.dispose()
    _engine = None
    _session_factory = None
    if _mongo is not None:
        await _mongo.close()
    _mongo = None
