"""Verify SQLite connection settings and transactional behavior."""

from pathlib import Path

import pytest
from sqlalchemy import text

from app.database import open_database


@pytest.mark.asyncio
async def test_connection_pragmas_are_applied_on_each_connection(
    tmp_path: Path,
) -> None:
    async with (
        open_database(tmp_path / "test.sqlite3") as database,
        database.engine.connect() as first,
        database.engine.connect() as second,
    ):
        for connection in (first, second):
            expected = {
                "journal_mode": "wal",
                "foreign_keys": 1,
                "busy_timeout": 5000,
                "synchronous": 2,
                "wal_autocheckpoint": 1000,
            }
            for pragma, value in expected.items():
                result = await connection.exec_driver_sql(f"PRAGMA {pragma}")
                assert result.scalar_one() == value


@pytest.mark.asyncio
async def test_rollback_and_wal_read_during_write(tmp_path: Path) -> None:
    async with open_database(tmp_path / "test.sqlite3") as database:
        async with database.engine.begin() as connection:
            await connection.execute(text("CREATE TABLE sample (value INTEGER)"))
            await connection.execute(text("INSERT INTO sample VALUES (1)"))

        async with database.sessions() as writer, database.sessions() as reader:
            await writer.execute(text("INSERT INTO sample VALUES (2)"))
            result = await reader.execute(text("SELECT value FROM sample"))
            assert result.scalars().all() == [1]
            await writer.rollback()

        async with database.sessions() as session:
            result = await session.execute(text("SELECT value FROM sample"))
            assert result.scalars().all() == [1]
