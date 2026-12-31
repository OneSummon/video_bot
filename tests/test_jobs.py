"""Job checkpoints and exclusive running slot."""

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from alembic.config import Config
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from alembic import command
from app.database import open_database
from app.job_states import JobStatus
from app.models import DownloadJob, Title, User
from app.repositories import JobRepository


def test_exclusive_claim_and_checkpoint_recovery(tmp_path: Path) -> None:
    config = Config("alembic.ini")
    path = tmp_path / "jobs.sqlite3"
    config.attributes["database_path"] = path
    command.upgrade(config, "head")
    command.check(config)

    async def verify() -> None:
        now = datetime.now(UTC)
        async with open_database(path) as db:
            async with db.sessions.begin() as session:
                session.add(User(telegram_id=1, created_at=now))
                session.add(
                    Title(tmdb_id=1, media_type="movie", metadata_updated_at=now)
                )
            async with db.sessions.begin() as session:
                repo = JobRepository(session)
                for _ in range(2):
                    await repo.add(
                        DownloadJob(
                            user_id=1,
                            title_id=1,
                            status=JobStatus.PENDING,
                            created_at=now,
                            deadline_at=now + timedelta(minutes=30),
                            tried_releases=["hash"],
                            workspace="/data/downloads/job_1",
                            source_path="/data/downloads/job_1/source/movie.mkv",
                            output_path="/data/downloads/job_1/output/video.mp4",
                        )
                    )

            async def claim(job_id: int) -> bool:
                try:
                    async with db.sessions.begin() as session:
                        return await JobRepository(session).claim(job_id)
                except IntegrityError:
                    return False

            assert sorted(await asyncio.gather(claim(1), claim(2))) == [False, True]
        async with open_database(path) as db:
            async with db.sessions() as session:
                jobs = list(
                    (
                        await session.scalars(
                            select(DownloadJob).order_by(DownloadJob.id)
                        )
                    ).all()
                )
                assert {job.status for job in jobs} == {"PENDING", "SEARCHING"}
                assert jobs[0].tried_releases == ["hash"]
                assert jobs[0].deadline_at == now + timedelta(minutes=30)
                assert jobs[0].workspace == "/data/downloads/job_1"
                assert jobs[0].output_path == "/data/downloads/job_1/output/video.mp4"
            for status, slot in [
                ("INVALID", None),
                ("SEARCHING", None),
                ("PENDING", 1),
            ]:
                with pytest.raises(IntegrityError):
                    async with db.sessions.begin() as session:
                        await JobRepository(session).add(
                            DownloadJob(
                                user_id=1,
                                title_id=1,
                                status=status,
                                active_slot=slot,
                                created_at=now,
                            )
                        )

    asyncio.run(verify())
