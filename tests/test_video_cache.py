"""Reusable identifiers are scoped to a title and source."""

import asyncio
from datetime import UTC, datetime
from pathlib import Path

import pytest
from alembic.config import Config
from sqlalchemy.exc import IntegrityError

from alembic import command
from app.database import open_database
from app.models import Title, VideoCache
from app.repositories import VideoCacheRepository


def test_cache_replacement_and_invalidation(tmp_path: Path) -> None:
    config = Config("alembic.ini")
    path = tmp_path / "test.sqlite3"
    config.attributes["database_path"] = path
    command.upgrade(config, "head")

    async def verify() -> None:
        now = datetime.now(UTC)

        def video(
            title: int, source: int, season: int | None, episode: int | None
        ) -> VideoCache:
            return VideoCache(
                title_id=title,
                season_number=season,
                episode_number=episode,
                source_id=source,
                file_id=f"file-{source}",
                file_unique_id="unique",
                resolution="1080p",
                audio_version="dub",
                size=100,
                saved_at=now,
            )

        async with open_database(path) as db:
            async with db.sessions.begin() as session:
                session.add_all(
                    [
                        Title(tmdb_id=1, media_type="movie", metadata_updated_at=now),
                        Title(tmdb_id=2, media_type="series", metadata_updated_at=now),
                    ]
                )
            async with db.sessions.begin() as session:
                repo = VideoCacheRepository(session)
                await repo.put(video(1, 1, None, None))
                await repo.put(video(1, 2, None, None))
                await repo.put(video(2, 1, 0, 1))
            async with db.sessions() as session:
                repo = VideoCacheRepository(session)
                movie = await repo.get(1, None, None)
                assert movie is not None and movie.file_id == "file-2"
                episode = await repo.get(2, 0, 1)
                assert episode is not None and episode.source_id == 1
            with pytest.raises(IntegrityError):
                async with db.sessions.begin() as session:
                    await VideoCacheRepository(session).put(video(2, 1, 1, None))
            async with db.sessions.begin() as session:
                await VideoCacheRepository(session).invalidate_source(1)
            async with db.sessions() as session:
                repo = VideoCacheRepository(session)
                assert await repo.get(2, 0, 1) is None
                assert await repo.get(1, None, None) is not None

    asyncio.run(verify())
