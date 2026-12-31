"""Persistence behavior on a migrated SQLite database."""

import asyncio
from datetime import UTC, datetime
from pathlib import Path

import pytest
from alembic.config import Config
from sqlalchemy.exc import IntegrityError, StatementError

from alembic import command
from app.database import open_database
from app.models import Title, User
from app.repositories import TitleRepository, UserRepository


@pytest.fixture
def migrated_database(tmp_path: Path) -> Path:
    root = Path(__file__).resolve().parents[1]
    config = Config(str(root / "alembic.ini"))
    path = tmp_path / "catalog.sqlite3"
    config.attributes["database_path"] = path
    command.upgrade(config, "head")
    command.check(config)
    return path


def test_persist_users_and_unique_titles(migrated_database: Path) -> None:
    async def verify() -> None:
        now = datetime.now(UTC)
        async with open_database(migrated_database) as db:
            async with db.sessions.begin() as session:
                users = UserRepository(session)
                titles = TitleRepository(session)
                await users.add(User(telegram_id=9_000_000_000, created_at=now))
                await titles.add(
                    Title(
                        tmdb_id=42,
                        media_type="movie",
                        localized_title="Example",
                        original_title="Original",
                        release_year=2020,
                        poster_path="/poster.jpg",
                        metadata_updated_at=now,
                    )
                )
                await titles.add(
                    Title(tmdb_id=42, media_type="series", metadata_updated_at=now)
                )

            async with db.sessions() as session:
                user = await UserRepository(session).get(9_000_000_000)
                movie = await TitleRepository(session).get_by_tmdb(42, "movie")
                series = await TitleRepository(session).get_by_tmdb(42, "series")
                assert user is not None and user.telegram_id == 9_000_000_000
                assert user.created_at == now
                assert movie is not None and movie.localized_title == "Example"
                assert movie.original_title == "Original"
                assert movie.poster_path == "/poster.jpg"
                assert movie.metadata_updated_at == now
                assert series is not None and series.id != movie.id

            with pytest.raises(IntegrityError):
                async with db.sessions.begin() as session:
                    await TitleRepository(session).add(
                        Title(tmdb_id=42, media_type="movie", metadata_updated_at=now)
                    )

    asyncio.run(verify())


def test_invalid_media_type_and_naive_time_are_rejected(
    migrated_database: Path,
) -> None:
    async def verify() -> None:
        async with open_database(migrated_database) as db:
            with pytest.raises(IntegrityError):
                async with db.sessions.begin() as session:
                    await TitleRepository(session).add(
                        Title(
                            tmdb_id=1,
                            media_type="invalid",
                            metadata_updated_at=datetime.now(UTC),
                        )
                    )
            with pytest.raises(StatementError, match="timezone-aware"):
                async with db.sessions.begin() as session:
                    await UserRepository(session).add(
                        User(telegram_id=2, created_at=datetime(2020, 1, 1))
                    )

    asyncio.run(verify())


def test_repositories_do_not_commit(migrated_database: Path) -> None:
    async def verify() -> None:
        async with open_database(migrated_database) as db:
            async with db.sessions() as session:
                await UserRepository(session).add(
                    User(telegram_id=123, created_at=datetime.now(UTC))
                )
                await session.rollback()
            async with db.sessions() as session:
                assert await UserRepository(session).get(123) is None

    asyncio.run(verify())
