"""Transactional catalog and per-user lists."""

from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models import Favorite, History, Title, User
from app.repositories import FavoriteRepository, HistoryRepository
from app.tmdb import Movie, Series


class Library:
    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self.sessions = sessions

    async def card(
        self, user: int, item: Movie | Series, desired: bool | None = None
    ) -> tuple[bool, list[tuple[int, int]]]:
        now = datetime.now(UTC)
        when = item.release_date if isinstance(item, Movie) else item.first_air_date
        fields = {
            "localized_title": item.title if isinstance(item, Movie) else item.name,
            "original_title": item.original_title
            if isinstance(item, Movie)
            else item.original_name,
            "release_year": when.year if when else None,
            "poster_path": item.poster_path,
            "metadata_updated_at": now,
        }
        async with self.sessions.begin() as s:
            await s.execute(
                insert(User)
                .values(telegram_id=user, created_at=now)
                .on_conflict_do_nothing()
            )
            statement = insert(Title).values(
                tmdb_id=item.id,
                media_type="movie" if isinstance(item, Movie) else "series",
                **fields,
            )
            uid = (
                await s.execute(
                    statement.on_conflict_do_update(
                        index_elements=["tmdb_id", "media_type"], set_=fields
                    ).returning(Title.id)
                )
            ).scalar_one()
            if desired is True:
                await s.execute(
                    insert(Favorite)
                    .values(user_id=user, title_id=uid, added_at=now)
                    .on_conflict_do_nothing()
                )
            elif desired is False:
                await FavoriteRepository(s).remove(user, uid)
            saved = await s.scalar(
                select(Favorite.id).where(
                    Favorite.user_id == user, Favorite.title_id == uid
                )
            )
            rows = await s.execute(
                select(History.season_number, History.episode_number)
                .where(History.user_id == user, History.title_id == uid)
                .order_by(History.delivered_at.desc(), History.id.desc())
            )
            return saved is not None, [
                (a, b) for a, b in rows if a is not None and b is not None
            ]

    async def page(self, user: int, history: bool, page: int) -> list[Title]:
        table = History if history else Favorite
        stamp = History.delivered_at if history else Favorite.added_at
        query = (
            select(Title)
            .join(table, table.title_id == Title.id)
            .where(table.user_id == user)
            .group_by(Title.id)
            .order_by(func.max(stamp).desc(), func.max(table.id).desc())
            .offset((page - 1) * 5)
            .limit(6)
        )
        async with self.sessions() as s:
            return list(await s.scalars(query))

    async def clear(self, user: int, *, confirmed: bool) -> None:
        if confirmed:
            async with self.sessions.begin() as s:
                await HistoryRepository(s).clear(user)
