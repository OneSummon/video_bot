"""SQLite engine and session ownership."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import URL, event
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """Shared metadata for models and migrations."""


@dataclass(frozen=True)
class Database:
    engine: AsyncEngine
    sessions: async_sessionmaker[AsyncSession]


@asynccontextmanager
async def open_database(path: Path) -> AsyncIterator[Database]:
    """Create and initialize an engine owned by the caller's context."""
    url = URL.create("sqlite+aiosqlite", database=str(path))
    engine = create_async_engine(url)

    @event.listens_for(engine.sync_engine, "connect")
    def configure_connection(connection: Any, _record: Any) -> None:
        cursor = connection.cursor()
        try:
            for statement in (
                "PRAGMA foreign_keys=ON",
                "PRAGMA busy_timeout=5000",
                "PRAGMA synchronous=FULL",
                "PRAGMA wal_autocheckpoint=1000",
            ):
                cursor.execute(statement)
        finally:
            cursor.close()

    try:
        async with engine.connect() as connection:
            result = await connection.exec_driver_sql("PRAGMA journal_mode=WAL")
            if result.scalar_one().lower() != "wal":
                raise RuntimeError("SQLite WAL mode could not be enabled")
        yield Database(engine, async_sessionmaker(engine, expire_on_commit=False))
    finally:
        await engine.dispose()
