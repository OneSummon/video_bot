"""Delivery evidence, bounded sends and retained media."""

import asyncio
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from typing import Literal

import structlog
from aiogram import Bot
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramRetryAfter,
)
from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardMarkup, Video
from pydantic import BaseModel
from sqlalchemy import delete, select
from sqlalchemy.exc import SQLAlchemyError

from app.acquisition import Cleanup
from app.discovery import Rows, button, home, successor
from app.job_states import JobStatus as State
from app.manager import AttemptFailed, DownloadManager
from app.models import DownloadJob as Job
from app.models import Favorite, History, Title, VideoCache
from app.navigation import LOCAL, Nav, RequestVideo
from app.repositories import HistoryRepository, VideoCacheRepository
from app.tmdb import Series, Tmdb


class Control(CallbackData, prefix="j"):
    action: Literal[
        "received",
        "resend",
        "cancel",
        "yes",
        "no",
        "queue",
        "remove",
        "clear",
        "all",
        "back",
    ]
    job: int
    stamp: int = 0


class Media(BaseModel):
    source: int
    audio: str
    resolution: str
    size: int
    episode_name: str = ""
    width: int | None = None
    height: int | None = None


class Unknown(Exception):
    """Telegram may already have accepted the send."""


class InvalidIdentifier(Exception):
    """A confirmed invalid cached identifier."""


def request(job: Job, title: Title) -> RequestVideo:
    return RequestVideo(
        title=title.tmdb_id, season=job.season_number, episode=job.episode_number
    )


def name(job: Job, title: Title) -> str:
    text = title.localized_title or title.original_title or "Видео"
    if title.release_year:
        text += f" ({title.release_year})"
    if job.season_number is not None:
        text += f" · Сезон {job.season_number} · Серия {job.episode_number}"
    return text


def caption(job: Job, title: Title, media: Media) -> str:
    return "\n".join(
        filter(
            None,
            [
                name(job, title),
                media.episode_name,
                f"🎙 {media.audio} · {media.resolution} · {media.size / 1000000:.1f} МБ",
            ],
        )
    )


def expired(job: Job, now: datetime, absolute: int, response: int) -> bool:
    return bool(
        (job.unknown_at and now >= job.unknown_at + timedelta(seconds=absolute))
        or (
            job.prompt_sent_at
            and now >= job.prompt_sent_at + timedelta(seconds=response)
        )
    )


def markup(rows: Rows) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=rows)


class Delivery:
    def __init__(
        self,
        bot: Bot,
        manager: DownloadManager,
        cleanup: Cleanup,
        api: Tmdb,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.bot = bot
        self.m = manager
        self.clean = cleanup
        self.api = api
        self.sleep = sleep
        self.busy: set[int] = set()

    async def actions(self, j: Job, t: Title) -> Rows:
        from aiohttp import ClientError

        series = j.season_number is not None
        card = Nav(
            action="card",
            title=t.tmdb_id,
            kind="tv" if series else "movie",
            origin="history",
        )
        rows: Rows = []
        if series:
            try:
                info = await self.api.title("tv", t.tmdb_id)
                if isinstance(info, Series):
                    following = await successor(
                        self.api,
                        info,
                        (j.season_number or 0, j.episode_number or 0),
                        self.m.clock().astimezone(LOCAL).date(),
                    )
                    if following:
                        rows.append([button("Следующая серия", following)])
            except ClientError, TimeoutError, ValueError:
                info = None
            rows.append(
                [button("Выбрать серию", card.model_copy(update={"action": "seasons"}))]
            )
        else:
            async with self.m.sessions() as s:
                saved = await s.scalar(
                    select(Favorite.id).where(
                        Favorite.user_id == j.user_id, Favorite.title_id == j.title_id
                    )
                )
            rows.append(
                [
                    button(
                        "Убрать из избранного" if saved else "Добавить в избранное",
                        card.model_copy(
                            update={"action": "remove" if saved else "add"}
                        ),
                    )
                ]
            )
        rows.append([button("Карточка", card), home()])
        return rows

    async def send(self, j: Job, t: Title, media: Media, video: str) -> Video:
        if not j.deadline_at:
            raise AttemptFailed("deadline")
        controls = markup(await self.actions(j, t))
        cfg = self.m.cfg
        for i, delay in enumerate((0, *cfg.send_retry_delays_seconds)):
            remaining = (j.deadline_at - self.m.clock()).total_seconds()
            if remaining <= delay:
                raise AttemptFailed("deadline")
            if i:
                await self.bot.send_message(j.user_id, f"Повторяю отправку · {i} из 3")
                await self.sleep(delay)
            remaining = (j.deadline_at - self.m.clock()).total_seconds()
            if remaining <= 0:
                raise AttemptFailed("deadline")
            try:
                async with asyncio.timeout(remaining + cfg.send_extension_seconds):
                    msg = await self.bot.send_video(
                        j.user_id,
                        video,
                        caption=caption(j, t, media),
                        reply_markup=controls,
                        supports_streaming=True,
                        width=media.width,
                        height=media.height,
                        request_timeout=int(remaining + cfg.send_extension_seconds) + 1,
                    )
                if not msg.video:
                    raise Unknown
                structlog.get_logger().info(
                    "video_dimensions",
                    component="delivery",
                    job_id=j.id,
                    requested_width=media.width,
                    requested_height=media.height,
                    returned_width=msg.video.width,
                    returned_height=msg.video.height,
                )
                return msg.video
            except TelegramRetryAfter as e:
                if i >= 3 or e.retry_after > cfg.send_retry_delays_seconds[i]:
                    raise AttemptFailed("rate limit") from e
            except TelegramBadRequest as e:
                if not video.startswith("file:") and any(
                    k in e.message.lower()
                    for k in (
                        "wrong file identifier",
                        "file_reference_expired",
                        "file_id_invalid",
                        "wrong remote file identifier",
                    )
                ):
                    raise InvalidIdentifier from e
                raise AttemptFailed("invalid video") from e
            except TelegramForbiddenError as e:
                raise AttemptFailed("forbidden") from e
            except (TelegramAPIError, TimeoutError, OSError) as e:
                raise Unknown from e
        raise AttemptFailed("send failed")

    async def finish(
        self, uid: int, media: Media | None = None, video: Video | None = None
    ) -> None:
        async with self.m.sessions.begin() as s:
            j = await s.get_one(Job, uid)
            if j.status not in {State.UPLOADING, State.DELIVERY_UNKNOWN}:
                return
            now = self.m.clock()
            values = {
                "user_id": j.user_id,
                "title_id": j.title_id,
                "season_number": j.season_number,
                "episode_number": j.episode_number,
            }
            await HistoryRepository(s).record(History(**values, delivered_at=now))
            if video and media:
                await VideoCacheRepository(s).put(
                    VideoCache(
                        title_id=j.title_id,
                        season_number=j.season_number,
                        episode_number=j.episode_number,
                        source_id=media.source,
                        file_id=video.file_id,
                        file_unique_id=video.file_unique_id,
                        resolution=media.resolution,
                        video_width=media.width,
                        video_height=media.height,
                        audio_version=media.audio,
                        size=media.size,
                        saved_at=now,
                    )
                )
            j.status = State.COMPLETED
            j.active_slot = None
            j.cleanup_pending = bool(j.workspace)
        if j.progress_message_id:
            try:
                await self.bot.delete_message(j.user_id, j.progress_message_id)
            except TelegramAPIError:
                return

    async def uncertain(self, uid: int) -> None:
        async with self.m.sessions.begin() as s:
            j = await s.get_one(Job, uid)
            if j.status == State.COMPLETED:
                return
            j.status = State.DELIVERY_UNKNOWN
            j.active_slot = None
            j.unknown_at = j.unknown_at or self.m.clock()
            j.prompt_sent_at = None
        self.m.wake.set()

    async def deliver(self, j: Job, t: Title, media: Media, video: str) -> None:
        self.busy.add(j.id)
        try:
            result = await self.send(j, t, media, video)
            await self.finish(j.id, media, result)
        except Unknown, SQLAlchemyError:
            await self.uncertain(j.id)
        finally:
            self.busy.discard(j.id)

    async def check(self) -> None:
        async with self.m.sessions() as s:
            rows = (
                await s.execute(
                    select(Job, Title)
                    .join(Title)
                    .where(Job.status == State.DELIVERY_UNKNOWN)
                )
            ).all()
        cfg = self.m.cfg
        for j, t in rows:
            if j.id in self.busy:
                continue
            self.busy.add(j.id)
            try:
                if j.workspace and expired(
                    j,
                    self.m.clock(),
                    cfg.uncertain_retention_seconds,
                    cfg.uncertain_response_seconds,
                ):
                    await self.clean.clear(j.id, expired=True)
                if not j.prompt_sent_at:
                    controls = markup(
                        [
                            [
                                button(
                                    "✅ Видео получено",
                                    Control(action="received", job=j.id),
                                )
                            ],
                            [
                                button(
                                    "🔄 Отправить повторно",
                                    Control(action="resend", job=j.id),
                                )
                            ],
                        ]
                    )
                    await self.bot.send_message(
                        j.user_id,
                        name(j, t) + "\nПроверь, пожалуйста, появилось ли видео в чате",  # noqa: RUF001
                        reply_markup=controls,
                    )
                    async with self.m.sessions.begin() as s:
                        current = await s.get_one(Job, j.id)
                        current.prompt_sent_at = self.m.clock()
            except TelegramAPIError, AttemptFailed:
                continue
            finally:
                self.busy.discard(j.id)

    async def invalidate(self, enabled: set[int]) -> None:
        async with self.m.sessions.begin() as s:
            await s.execute(
                delete(VideoCache).where(VideoCache.source_id.not_in(enabled))
            )

    async def reuse(
        self, user: int, t: Title, r: RequestVideo, enabled: set[int]
    ) -> bool:
        async with self.m.sessions.begin() as s:
            cached = await VideoCacheRepository(s).get(t.id, r.season, r.episode)
            if (
                not cached
                or cached.source_id not in enabled
                or not cached.video_width
                or not cached.video_height
            ):
                return False
            now = self.m.clock()
            j = Job(
                title_id=t.id,
                user_id=user,
                season_number=r.season,
                episode_number=r.episode,
                status=State.DELIVERY_UNKNOWN,
                created_at=now,
                unknown_at=now,
                deadline_at=now + timedelta(seconds=self.m.cfg.job_deadline_seconds),
            )
            s.add(j)
            await s.flush()
            media = Media(
                source=cached.source_id,
                audio=cached.audio_version,
                resolution=cached.resolution,
                size=cached.size,
                width=cached.video_width,
                height=cached.video_height,
            )
        try:
            await self.deliver(j, t, media, cached.file_id)
        except (InvalidIdentifier, AttemptFailed) as e:
            async with self.m.sessions.begin() as s:
                await s.execute(delete(Job).where(Job.id == j.id))
                if isinstance(e, InvalidIdentifier):
                    await s.execute(
                        delete(VideoCache).where(
                            VideoCache.id == cached.id,
                            VideoCache.file_id == cached.file_id,
                        )
                    )
                    return False
            raise
        return True
