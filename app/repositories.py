"""Data access for user identities and title metadata."""

from sqlalchemy import delete, select, update
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.job_states import JobStatus
from app.models import (
    DownloadJob,
    Favorite,
    History,
    MediaType,
    Title,
    User,
    VideoCache,
)


class UserRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, user: User) -> None:
        self._session.add(user)
        await self._session.flush()

    async def get(self, telegram_id: int) -> User | None:
        return await self._session.get(User, telegram_id)


class TitleRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, title: Title) -> None:
        self._session.add(title)
        await self._session.flush()

    async def get_by_tmdb(self, tmdb_id: int, media_type: MediaType) -> Title | None:
        query = select(Title).where(
            Title.tmdb_id == tmdb_id, Title.media_type == media_type
        )
        return (await self._session.execute(query)).scalar_one_or_none()


class FavoriteRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, favorite: Favorite) -> None:
        self._session.add(favorite)
        await self._session.flush()

    async def list_page(
        self, user_id: int, *, offset: int, limit: int
    ) -> list[Favorite]:
        if offset < 0 or limit <= 0:
            raise ValueError("invalid pagination")
        query = (
            select(Favorite)
            .where(Favorite.user_id == user_id)
            .order_by(Favorite.added_at.desc(), Favorite.id.desc())
            .offset(offset)
            .limit(limit)
        )
        return list((await self._session.scalars(query)).all())

    async def remove(self, user_id: int, title_id: int) -> bool:
        result = await self._session.execute(
            delete(Favorite)
            .where(Favorite.user_id == user_id, Favorite.title_id == title_id)
            .returning(Favorite.id)
        )
        return result.scalar_one_or_none() is not None


class HistoryRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def record(self, history: History) -> None:
        values = {
            "user_id": history.user_id,
            "title_id": history.title_id,
            "season_number": history.season_number,
            "episode_number": history.episode_number,
            "delivered_at": history.delivered_at,
        }
        statement = insert(History).values(**values)
        if history.season_number is None:
            columns = ["user_id", "title_id"]
            where = History.season_number.is_(None)
        else:
            columns = ["user_id", "title_id", "season_number", "episode_number"]
            where = History.season_number.is_not(None)
        statement = statement.on_conflict_do_update(
            index_elements=columns,
            index_where=where,
            set_={"delivered_at": statement.excluded.delivered_at},
        )
        await self._session.execute(statement)

    async def clear(self, user_id: int) -> None:
        await self._session.execute(delete(History).where(History.user_id == user_id))


class VideoCacheRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def put(self, video: VideoCache) -> None:
        names = (
            "title_id",
            "season_number",
            "episode_number",
            "source_id",
            "file_id",
            "file_unique_id",
            "resolution",
            "video_width",
            "video_height",
            "audio_version",
            "size",
            "saved_at",
        )
        statement = insert(VideoCache).values(
            **{name: getattr(video, name) for name in names}
        )
        columns = ["title_id"]
        if video.season_number is not None:
            columns.extend(["season_number", "episode_number"])
            where = VideoCache.season_number.is_not(None)
        else:
            where = VideoCache.season_number.is_(None)
        await self._session.execute(
            statement.on_conflict_do_update(
                index_elements=columns,
                index_where=where,
                set_={name: getattr(statement.excluded, name) for name in names[3:]},
            )
        )

    async def get(
        self, title_id: int, season: int | None, episode: int | None
    ) -> VideoCache | None:
        query = select(VideoCache).where(
            VideoCache.title_id == title_id,
            VideoCache.season_number == season,
            VideoCache.episode_number == episode,
        )
        return (await self._session.scalars(query)).one_or_none()

    async def invalidate_source(self, source_id: int) -> None:
        await self._session.execute(
            delete(VideoCache).where(VideoCache.source_id == source_id)
        )


class JobRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, job: DownloadJob) -> None:
        self._session.add(job)
        await self._session.flush()

    async def claim(self, job_id: int) -> bool:
        result = await self._session.execute(
            update(DownloadJob)
            .where(DownloadJob.id == job_id, DownloadJob.status == JobStatus.PENDING)
            .values(status=JobStatus.SEARCHING, active_slot=1)
            .returning(DownloadJob.id)
        )
        return result.scalar_one_or_none() is not None
