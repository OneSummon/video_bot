"""Favorites are isolated and uniquely owned."""

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from alembic.config import Config
from sqlalchemy.exc import IntegrityError

from alembic import command
from app.database import open_database
from app.models import Favorite, Title, User
from app.repositories import FavoriteRepository


def test_favorites_constraints_and_pagination(tmp_path: Path) -> None:
    config = Config("alembic.ini")
    path = tmp_path / "test.sqlite3"
    config.attributes["database_path"] = path
    command.upgrade(config, "head")

    async def verify() -> None:
        now = datetime.now(UTC)
        async with open_database(path) as db:
            async with db.sessions.begin() as session:
                session.add_all(
                    [User(telegram_id=i, created_at=now) for i in (1, 2)]
                    + [
                        Title(tmdb_id=i, media_type="movie", metadata_updated_at=now)
                        for i in (1, 2, 3)
                    ]
                )
            async with db.sessions.begin() as session:
                repo = FavoriteRepository(session)
                for i in (1, 2, 3):
                    await repo.add(
                        Favorite(
                            user_id=1, title_id=i, added_at=now + timedelta(seconds=i)
                        )
                    )
                await repo.add(Favorite(user_id=2, title_id=1, added_at=now))
            async with db.sessions() as session:
                repo = FavoriteRepository(session)
                assert [
                    item.title_id for item in await repo.list_page(1, offset=0, limit=2)
                ] == [3, 2]
                assert [
                    item.title_id for item in await repo.list_page(1, offset=2, limit=2)
                ] == [1]
                assert len(await repo.list_page(2, offset=0, limit=3)) == 1
                with pytest.raises(ValueError):
                    await repo.list_page(1, offset=-1, limit=1)
            for user_id, title_id in [(1, 1), (99, 1), (1, 99)]:
                with pytest.raises(IntegrityError):
                    async with db.sessions.begin() as session:
                        await FavoriteRepository(session).add(
                            Favorite(user_id=user_id, title_id=title_id, added_at=now)
                        )
            async with db.sessions.begin() as session:
                assert await FavoriteRepository(session).remove(1, 1)
                assert not await FavoriteRepository(session).remove(1, 1)

    asyncio.run(verify())
