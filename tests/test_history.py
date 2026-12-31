"""History constraints and repeat delivery."""

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from alembic.config import Config
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from alembic import command
from app.database import open_database
from app.models import History, Title, User
from app.repositories import HistoryRepository


def test_history_constraints_and_repeated_delivery(tmp_path: Path) -> None:
    config = Config("alembic.ini")
    path = tmp_path / "test.sqlite3"
    config.attributes["database_path"] = path
    command.upgrade(config, "head")

    async def verify() -> None:
        now = datetime.now(UTC)
        async with open_database(path) as db:
            async with db.sessions.begin() as session:
                session.add_all(
                    [
                        User(telegram_id=1, created_at=now),
                        User(telegram_id=2, created_at=now),
                        Title(tmdb_id=1, media_type="movie", metadata_updated_at=now),
                        Title(tmdb_id=2, media_type="series", metadata_updated_at=now),
                    ]
                )
            async with db.sessions.begin() as session:
                repo = HistoryRepository(session)
                await repo.record(History(user_id=1, title_id=1, delivered_at=now))
                await repo.record(
                    History(
                        user_id=1, title_id=1, delivered_at=now + timedelta(seconds=1)
                    )
                )
                await repo.record(
                    History(
                        user_id=1,
                        title_id=2,
                        season_number=0,
                        episode_number=1,
                        delivered_at=now,
                    )
                )
                await repo.record(History(user_id=2, title_id=1, delivered_at=now))
            async with db.sessions() as session:
                entries = list((await session.scalars(select(History))).all())
                assert len(entries) == 3
                assert entries[0].delivered_at == now + timedelta(seconds=1)
            for title, season, episode in [
                (1, 0, 1),
                (2, None, None),
                (2, 1, None),
                (2, -1, 1),
                (2, 0, 0),
            ]:
                with pytest.raises(IntegrityError):
                    async with db.sessions.begin() as session:
                        await HistoryRepository(session).record(
                            History(
                                user_id=1,
                                title_id=title,
                                season_number=season,
                                episode_number=episode,
                                delivered_at=now,
                            )
                        )
            async with db.sessions.begin() as session:
                await HistoryRepository(session).clear(1)
            async with db.sessions() as session:
                assert [
                    entry.user_id
                    for entry in (await session.scalars(select(History))).all()
                ] == [2]

    asyncio.run(verify())
