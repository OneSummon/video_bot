"""Private queue controls and delivery requests."""

import asyncio
import re
import time
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath

from aiogram import Router
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.filters.callback_data import CallbackData
from aiogram.types import CallbackQuery, Message
from aiohttp import ClientError
from sqlalchemy import select

from app.acquisition import ChoiceOption, SizeFallback
from app.delivery import Control, Delivery, Media, expired, markup, name, request
from app.discovery import Rows, button, home, released
from app.job_states import JobStatus as State
from app.manager import AttemptFailed, Refused
from app.matching import season_from_folder
from app.media import Stream
from app.models import DownloadJob as Job
from app.models import Title
from app.navigation import LOCAL, Nav, RequestVideo
from app.prowlarr import Prowlarr
from app.releases import Audio
from app.repositories import TitleRepository, VideoCacheRepository
from app.torrents import Conflict, Owned
from app.workspace import Workspace

STAGES = {
    State.SEARCHING: "🔍 Ищу видео",
    State.FETCHING_METADATA: "Подключаюсь",
    State.DOWNLOADING: "📥 Загружаю видео",
    State.VALIDATING: "Проверяю видео",
    State.REMUXING: "Подготавливаю видео",
    State.UPLOADING: "Отправляю видео",
}
REASONS = {
    "original": "Не удалось подтвердить оригинальную русскую аудиодорожку.",  # noqa: RUF001
    "audio": "Не удалось найти видео с полным русским дубляжом.",  # noqa: RUF001
    "audio_cancel": "Выбор аудиодорожки отменён.",
    "audio_timeout": "Время выбора аудиодорожки истекло.",
    "size": "Не удалось найти видео подходящего размера.",  # noqa: RUF001
    "format": "Не удалось найти видео в поддерживаемом формате.",  # noqa: RUF001
    "exhausted": "Не удалось загрузить видео.",  # noqa: RUF001
    "deadline": "Не удалось подготовить видео за отведённое время.",  # noqa: RUF001
    "empty": "По запросу не найдено доступных раздач.",
    "no_sources": "Нет доступных источников для этого запроса.",
    "unmatched": (
        "Раздачи найдены, но среди них нет подходящих по названию, "
        "сезону, году или другим условиям."
    ),
    "selected_unavailable": (
        "Выбранная раздача больше недоступна или не проходит проверку."
    ),
    "cancel": "Загрузка отменена.",
    "full": "Очередь заполнена.",
    "duplicate": "Видео уже в очереди.",
    "sending": "Дождись завершения отправки.",
}


def failure(code: str) -> str:
    return REASONS.get(code, "Сервис временно недоступен. Попробуй немного позже.")


class ReleaseChoice(CallbackData, prefix="release"):
    job: int
    index: int
    page: int = 0


class AudioTrackChoice(CallbackData, prefix="audio"):
    job: int
    index: int


class Interaction:
    def __init__(self, d: Delivery, search: Prowlarr) -> None:
        self.d = d
        self.m = d.m
        self.bot = d.bot
        self.search = search
        self.requests: set[tuple[int, str]] = set()
        self.views: dict[int, str] = {}
        self.details: dict[int, str] = {}
        self.previous: dict[int, tuple[float, int]] = {}
        self.release_choices: dict[
            int, tuple[int, float, list[ChoiceOption], bool, bool, int | None]
        ] = {}
        self.audio_choices: dict[
            int, tuple[int, asyncio.Future[int], int, frozenset[int]]
        ] = {}

    async def enqueue(self, user: int, r: RequestVideo) -> None:
        if (r.season is None) != (r.episode is None):
            raise Refused("empty")
        async with self.m.sessions() as s:
            t = await TitleRepository(s).get_by_tmdb(
                r.title, "movie" if r.season is None else "series"
            )
            if not t:
                raise Refused("empty")
            cache = await VideoCacheRepository(s).get(t.id, r.season, r.episode)
        if cache:
            sources = await self.search.sources(time.monotonic() + 10)
            await self.d.invalidate({v.id for v in sources if v.enable})
            enabled = {
                v.id
                for v in sources
                if v.enable and self.search.permitted(v, t.localized_title or "")
            }
            if await self.d.reuse(user, t, r, enabled):
                return
        if r.season is not None and r.episode:
            ep = await self.d.api.episode(t.tmdb_id, r.season, r.episode)
            if not released(ep, self.m.clock().astimezone(LOCAL).date()):
                raise Refused("empty")
        await self.m.admit(user, t.id, r.season, r.episode)
        if not await self.m.waiting(user):
            return
        async with self.m.sessions() as s:
            active = await s.scalar(select(Job).where(Job.active_slot == 1))
        if active and active.user_id != user:
            await self.bot.send_message(user, "Видео добавлено в очередь.")

    def choice_rows(
        self, j: Job, t: Title, options: list[ChoiceOption], page: int
    ) -> Rows:
        start = page * 8
        rows: Rows = []
        for index, option in enumerate(options[start : start + 8], start=start):
            if option.entry:
                path = PurePosixPath(option.entry.name.replace("\\", "/"))
                season = season_from_folder(path.parent.name)
                number = re.match(
                    r"^0*(\d{1,3})(?!\d)(?!\s*[-+]\s*\d)(?:[ ._-]|$)", path.stem
                )
                if season is not None and number:
                    season_number, episode = season, int(number[1])
                    if episode >= 100 and episode // 100 == season_number:
                        episode %= 100
                    label = f"Сезон {season_number} · серия {episode}"
                else:
                    label = " / ".join(path.parts[-2:])
                    label = "".join(c for c in label if c.isprintable())[-70:]
                label = f"{label} · {option.entry.size / 1e6:.0f} МБ"
            else:
                item = option.candidate
                label = " ".join(
                    "".join(c for c in item.release.title if c.isprintable()).split()
                )[:70]
                label = (
                    f"{label} · {item.resolution or '?'}p · сиды {item.release.seeders}"
                )
                if item.audio == Audio.FOREIGN_UNVERIFIED:
                    label += " · озвучка не подтверждена"
            rows.append(
                [button(f"{index + 1}. {label}", ReleaseChoice(job=j.id, index=index))]
            )
        nav = []
        if page > 0:
            nav.append(button("←", ReleaseChoice(job=j.id, index=-1, page=page - 1)))
        if start + 8 < len(options):
            nav.append(button("→", ReleaseChoice(job=j.id, index=-1, page=page + 1)))
        if nav:
            rows.append(nav)
        rows.append([button("Повторить", request(j, t)), home()])
        if j.season_number is not None:
            rows.append(
                [
                    button(
                        "Выбрать серию",
                        Nav(
                            action="seasons",
                            kind="tv",
                            title=t.tmdb_id,
                            origin="history",
                        ),
                    )
                ]
            )
        return rows

    def choice_text(
        self,
        options: list[ChoiceOption],
        page: int,
        *,
        files: bool,
        audio: bool,
        too_large: int | None = None,
    ) -> str:
        if too_large is not None:
            if too_large <= 2_000_000_000:
                header = "При подготовке видео достигнут лимит 2000 МБ."
            else:
                header = (
                    "Нужное видео в выбранной раздаче занимает "
                    f"{too_large / 1e6:.0f} МБ. Лимит бота — 2000 МБ."
                )
            header += (
                "\n\nНе удалось автоматически подобрать подходящую раздачу "  # noqa: RUF001
                "с той же озвучкой."  # noqa: RUF001
            )
            if options:
                header += " Выбери другой вариант. Его размер проверится после выбора."  # noqa: RUF001
            else:
                header += " Повтори поиск, чтобы проверить другие варианты."
        elif files:
            header = (
                "Не удалось определить нужную серию. Выбери её в списке ниже "  # noqa: RUF001
                "или повтори поиск другой раздачи."
            )
        elif audio:
            header = (
                "Тип озвучки не подтверждён. Выбери раздачу. "
                "После загрузки нужно будет выбрать дорожку полного русского дубляжа."
            )
        else:
            header = (
                "Не удалось уверенно сопоставить название. "  # noqa: RUF001
                "Выбери раздачу или повтори поиск. Бот ещё проверит файл и аудио."
            )
        lines = [header]
        if files:
            return header
        start = page * 8
        for index, option in enumerate(options[start : start + 8], start=start):
            value = (
                option.entry.name if option.entry else option.candidate.release.title
            )
            safe = " ".join("".join(c for c in value if c.isprintable()).split())
            if len(safe) > 180:
                safe = safe[:115] + " … " + safe[-60:]
            lines.append(f"{index + 1}. {safe}")
        return "\n\n".join(lines)

    async def report(
        self,
        j: Job,
        t: Title,
        reason: str,
        options: list[ChoiceOption] | None = None,
        *,
        files: bool = False,
        audio: bool = False,
        too_large: int | None = None,
    ) -> None:
        rows = [[button("Повторить", request(j, t)), home()]]
        message = failure(reason)
        if too_large is not None:
            message = self.choice_text(
                [], 0, files=False, audio=audio, too_large=too_large
            )
        if options:
            now = time.monotonic()
            self.release_choices = {
                job: entry
                for job, entry in self.release_choices.items()
                if entry[1] > now
            }
            self.release_choices[j.id] = (
                j.user_id,
                now + 900,
                options,
                files,
                audio,
                too_large,
            )
            rows = self.choice_rows(j, t, options, 0)
            message = self.choice_text(
                options, 0, files=files, audio=audio, too_large=too_large
            )
        elif j.season_number is not None:
            rows.append(
                [
                    button(
                        "Выбрать серию",
                        Nav(
                            action="seasons",
                            kind="tv",
                            title=t.tmdb_id,
                            origin="history",
                        ),
                    )
                ]
            )
        if j.progress_message_id:
            await self.bot.edit_message_text(
                message,
                chat_id=j.user_id,
                message_id=j.progress_message_id,
                reply_markup=markup(rows),
            )
        else:
            await self.bot.send_message(j.user_id, message, reply_markup=markup(rows))

    async def choose_audio(
        self, job: int, user: int, tracks: list[Stream], deadline: float
    ) -> int:
        loop = asyncio.get_running_loop()
        future: asyncio.Future[int] = loop.create_future()
        rows: Rows = []
        descriptions: list[str] = []
        omitted = False
        allowed = set()
        for track in tracks:
            if track.index < 0:
                continue
            tags = {key.lower(): value for key, value in track.tags.items()}
            title = " ".join(
                "".join(c for c in tags.get("title", "") if c.isprintable()).split()
            )[:60]
            language = tags.get("language", "und").casefold()[:12]
            codec = "".join(c for c in track.codec_name if c.isprintable())[:20]
            label = f"Дорожка {track.index} · {language} · {codec}"
            if title:
                label += f" · {title}"
            rows.append([button(label, AudioTrackChoice(job=job, index=track.index))])
            language_label = "русский" if language in {"ru", "rus"} else "не указан"
            description = (
                f"Дорожка {track.index}\nЯзык: {language_label}\n"
                f"Формат: {codec}\nНазвание: {title or 'не указано'}"  # noqa: RUF001
            )
            preview = "\n\n".join([*descriptions, description])
            if len(preview.encode("utf-16-le")) // 2 <= 3000:
                descriptions.append(description)
            else:
                omitted = True
            allowed.add(track.index)
        if not rows:
            raise AttemptFailed("audio")
        rows.append([button("Отменить загрузку", AudioTrackChoice(job=job, index=-1))])
        prompt = None
        old_detail = self.details.get(job)
        self.details[job] = "Ожидаю выбор аудиодорожки"
        try:
            async with asyncio.timeout_at(min(deadline, loop.time() + 300)):
                intro = (
                    "Тип озвучки не подтверждён.\n\n"
                    "Выбери дорожку только если это полный русский дубляж. "
                    "Закадровый перевод не подходит.\n\n"
                    "Бот не определяет тип озвучки по звуку."
                )
                details = "\n\n".join(descriptions)
                if omitted:
                    details += "\n\nОстальные дорожки указаны на кнопках ниже."  # noqa: RUF001
                prompt = await self.bot.send_message(
                    user,
                    f"{intro}\n\n{details}\n\nНа выбор отведено до 5 минут.",  # noqa: RUF001
                    reply_markup=markup(rows),
                )
                self.audio_choices[job] = (
                    user,
                    future,
                    prompt.message_id,
                    frozenset(allowed),
                )
                selected = await future
            if selected == -1:
                raise AttemptFailed("audio_cancel")
            return selected
        except TimeoutError as error:
            raise AttemptFailed("audio_timeout") from error
        finally:
            self.audio_choices.pop(job, None)
            if not future.done():
                future.cancel()
            if old_detail is None:
                self.details.pop(job, None)
            else:
                self.details[job] = old_detail
            if prompt:
                with suppress(TelegramAPIError, TimeoutError):
                    async with asyncio.timeout(3):
                        await self.bot.edit_message_reply_markup(
                            chat_id=user,
                            message_id=prompt.message_id,
                            reply_markup=None,
                        )

    async def progress(self, j: Job, t: Title) -> tuple[str, Rows]:
        async with self.m.sessions() as s:
            waiting = (
                await s.execute(
                    select(Job, Title)
                    .join(Title)
                    .where(Job.user_id == j.user_id, Job.status == State.PENDING)
                    .order_by(Job.created_at, Job.id)
                )
            ).all()
        if j.status == State.DOWNLOADING and j.id not in self.details:
            w = Workspace(self.m.cfg.path, j.id)
            try:
                edition = await asyncio.to_thread((w.path / "edition").read_text)
                _, audio, resolution = edition.split()
                self.details[j.id] = {
                    "unverified": "Русский оригинал предположительно",
                    "foreign_unverified": "Озвучка не подтверждена",
                    "dub": "Дубляж",
                    "original": "Русский оригинал",
                    "official": "Официальный дубляж",
                }[audio] + (" · " + resolution + "p" if resolution != "0" else "")
            except OSError, ValueError, KeyError:
                self.details[j.id] = ""
        lines = [STAGES[State(j.status)], name(j, t), self.details.get(j.id, "")]
        fallback = SizeFallback.parse(j.error_code)
        if (
            j.selected_release
            and fallback
            and fallback.voice
            and j.status in {State.SEARCHING, State.FETCHING_METADATA}
        ):
            lines.append("Ищу другую раздачу с той же озвучкой.")  # noqa: RUF001
        if j.attempt_count > 1:
            lines.append(f"Попытка {j.attempt_count} из {self.m.cfg.release_attempts}")
        if j.status == State.DOWNLOADING and j.torrent_identity:
            w = Workspace(self.m.cfg.path, j.id)
            q = self.d.clean.q
            entries = await q.files(Owned(j.id, j.torrent_identity, w.source))
            for e in entries:
                if str(w.source / e.name) != j.source_path:
                    continue
                now = time.monotonic()
                size = int(e.progress * e.size)
                before, old = self.previous.get(j.id, (now, size))
                speed = max(0, (size - old) / max(0.001, now - before))
                self.previous[j.id] = (now, size)
                bars = int(e.progress * 10)
                lines.extend(
                    [
                        "▓" * bars + "░" * (10 - bars) + f" {int(e.progress * 100)}%",
                        f"{size / 1e6:.1f} / {e.size / 1e6:.1f} МБ "
                        f"· {speed / 1e6:.1f} МБ/сек.",
                        f"Осталось примерно {int((e.size - size) / speed)} сек."
                        if speed
                        else "Оцениваю время…",
                    ]
                )
        elif j.status in {State.VALIDATING, State.REMUXING, State.UPLOADING}:
            lines.append("▓▓▓▓▓▓▓▓▓▓ 100%")
        lines.append(f"Очередь {len(waiting)} / {self.m.cfg.queue_capacity}")
        lines.extend(
            f"{i}. {name(job, title)}" for i, (job, title) in enumerate(waiting, 1)
        )
        rows: Rows = []
        view = self.views.get(j.id)
        if (
            j.cancel_requested_at
            and (self.m.clock() - j.cancel_requested_at).total_seconds()
            < self.m.cfg.cancel_confirmation_seconds
            and j.status != State.UPLOADING
        ):
            stamp = int(j.cancel_requested_at.timestamp() * 1000000)
            lines.append("Отменить загрузку? Временные файлы будут удалены.")
            rows.append(
                [
                    button("Отменить", Control(action="yes", job=j.id, stamp=stamp)),
                    button("Продолжить", Control(action="no", job=j.id, stamp=stamp)),
                ]
            )
        elif view == "clear":
            lines.append("Очистить очередь?")
            rows.append(
                [
                    button("Да", Control(action="all", job=j.id)),
                    button("Нет", Control(action="back", job=j.id)),
                ]
            )
        elif view == "queue":
            rows.extend(
                [
                    button(
                        "Убрать " + name(job, title),
                        Control(action="remove", job=job.id),
                    )
                ]
                for job, title in waiting
            )
            rows.append([button("Назад", Control(action="back", job=j.id))])
        else:
            if j.status != State.UPLOADING:
                rows.append(
                    [button("❌ Отменить загрузку", Control(action="cancel", job=j.id))]
                )
            if waiting:
                rows.extend(
                    [
                        [
                            button(
                                "📋 Управление очередью",
                                Control(action="queue", job=j.id),
                            )
                        ],
                        [
                            button(
                                "🗑 Очистить очередь", Control(action="clear", job=j.id)
                            )
                        ],
                    ]
                )
        return "\n".join(filter(None, lines)), rows

    async def refresh(self, j: Job, t: Title) -> None:
        text, rows = await self.progress(j, t)
        if j.progress_message_id:
            try:
                await self.bot.edit_message_text(
                    text,
                    chat_id=j.user_id,
                    message_id=j.progress_message_id,
                    reply_markup=markup(rows),
                )
                return
            except TelegramBadRequest as error:
                if "message to edit not found" not in error.message.lower():
                    raise
        msg = await self.bot.send_message(j.user_id, text, reply_markup=markup(rows))
        async with self.m.sessions.begin() as s:
            live = await s.get_one(Job, j.id)
            live.progress_message_id = msg.message_id
            j.progress_message_id = msg.message_id

    async def watch(self, uid: int) -> None:
        try:
            while True:
                async with self.m.sessions() as s:
                    j = await s.get_one(Job, uid)
                    t = await s.get_one(Title, j.title_id)
                if not j.active_slot:
                    return
                try:
                    await self.refresh(j, t)
                except TelegramAPIError, ClientError, Conflict, TimeoutError:
                    await asyncio.sleep(5)
                    continue
                await asyncio.sleep(5)
        finally:
            self.previous.pop(uid, None)
            self.views.pop(uid, None)
            self.details.pop(uid, None)

    async def answer_unknown(self, j: Job, t: Title, received: bool) -> None:
        if j.id in self.d.busy or j.status != State.DELIVERY_UNKNOWN:
            raise Refused("stale")
        self.d.busy.add(j.id)
        try:
            if received:
                await self.d.finish(j.id)
            else:
                cfg = self.m.cfg
                w = Workspace(cfg.path, j.id)
                now = self.m.clock()
                if (
                    not j.deadline_at
                    or now >= j.deadline_at
                    or expired(
                        j,
                        now,
                        cfg.uncertain_retention_seconds,
                        cfg.uncertain_response_seconds,
                    )
                    or not j.output_path
                    or not await asyncio.to_thread(Path(j.output_path).is_file)
                ):
                    await self.d.clean.clear(j.id, expired=True)
                    await self.enqueue(j.user_id, request(j, t))
                    return
                path = await asyncio.to_thread(w.check, Path(j.output_path))
                media = Media.model_validate_json(
                    await asyncio.to_thread((w.path / "delivery.json").read_bytes)
                )
                enabled = await self.search.enabled(
                    t.localized_title or "", time.monotonic() + 10
                )
                if media.source not in enabled:
                    raise Refused("empty")
                await self.d.deliver(j, t, media, path.as_uri())
            await self.d.clean.clear(j.id)
        finally:
            self.d.busy.discard(j.id)

    async def handle(self, user: int, c: Control) -> None:
        async with self.m.sessions() as s:
            j = await s.get(Job, c.job)
            if not j or j.user_id != user:
                raise Refused("stale")
            t = await s.get_one(Title, j.title_id)
        if c.action in {"received", "resend"}:
            await self.answer_unknown(j, t, c.action == "received")
            return
        if c.action == "remove":
            if not await self.m.remove(user, j.id):
                raise Refused("stale")
            return
        if not j.active_slot:
            raise Refused("stale")
        if c.action in {"yes", "no", "cancel"}:
            if j.status == State.UPLOADING or (c.action != "cancel" and not c.stamp):
                raise Refused("stale")
            stamp = datetime.fromtimestamp(c.stamp / 1000000, UTC) if c.stamp else None
            ok = await self.m.cancel(user, j.id, stamp=stamp, confirm=c.action == "yes")
            if c.action == "yes" and ok:
                await self.report(j, t, "cancel")
            elif not ok and c.action != "no":
                raise Refused("stale")
        elif c.action == "all":
            if self.views.pop(j.id, None) != "clear":
                raise Refused("stale")
            await self.m.remove(user, confirmed=True)
        else:
            self.views[j.id] = c.action

    def router(self) -> Router:
        router = Router()

        @router.callback_query(AudioTrackChoice.filter())
        @router.callback_query(ReleaseChoice.filter())
        @router.callback_query(RequestVideo.filter())
        @router.callback_query(Control.filter())
        async def callback(
            callback: CallbackQuery,
            callback_data: Control | RequestVideo | ReleaseChoice | AudioTrackChoice,
        ) -> None:
            user = callback.from_user.id
            msg = callback.message
            key = (user, callback.data or "")
            if (
                not isinstance(msg, Message)
                or msg.chat.id != user
                or key in self.requests
                or not msg.reply_markup
                or not any(
                    b.callback_data == callback.data
                    for row in msg.reply_markup.inline_keyboard
                    for b in row
                )
            ):
                await callback.answer("Кнопка устарела")
                return
            self.requests.add(key)
            try:
                if isinstance(callback_data, RequestVideo):
                    await callback.answer()
                    await self.enqueue(user, callback_data)
                elif isinstance(callback_data, AudioTrackChoice):
                    audio_choice = self.audio_choices.get(callback_data.job)
                    if (
                        not audio_choice
                        or audio_choice[0] != user
                        or audio_choice[2] != msg.message_id
                        or audio_choice[1].done()
                        or (
                            callback_data.index != -1
                            and callback_data.index not in audio_choice[3]
                        )
                    ):
                        raise Refused("stale")
                    async with self.m.sessions() as session:
                        job = await session.get(Job, callback_data.job)
                        if (
                            not job
                            or job.user_id != user
                            or not job.active_slot
                            or job.status not in {State.VALIDATING, State.REMUXING}
                        ):
                            raise Refused("stale")
                    audio_choice[1].set_result(callback_data.index)
                    await callback.answer("Выбор сохранён")
                elif isinstance(callback_data, ReleaseChoice):
                    choice = self.release_choices.get(callback_data.job)
                    if not choice or choice[0] != user or choice[1] <= time.monotonic():
                        raise Refused("stale")
                    async with self.m.sessions() as session:
                        previous = await session.get(Job, callback_data.job)
                        if (
                            not previous
                            or previous.user_id != user
                            or previous.status != State.FAILED
                        ):
                            raise Refused("stale")
                        title = await session.get_one(Title, previous.title_id)
                    if callback_data.index == -1:
                        if callback_data.page < 0 or callback_data.page * 8 >= len(
                            choice[2]
                        ):
                            raise Refused("stale")
                        await msg.edit_text(
                            self.choice_text(
                                choice[2],
                                callback_data.page,
                                files=choice[3],
                                audio=choice[4],
                                too_large=choice[5],
                            ),
                            reply_markup=markup(
                                self.choice_rows(
                                    previous, title, choice[2], callback_data.page
                                )
                            ),
                        )
                        await callback.answer()
                    else:
                        if callback_data.index < 0 or callback_data.index >= len(
                            choice[2]
                        ):
                            raise Refused("stale")
                        option = choice[2][callback_data.index]
                        candidate = option.candidate
                        selected = f"{candidate.release.indexerId}:{candidate.identity}"
                        if option.entry:
                            selected += f":{option.entry.index}"
                        await self.m.admit(
                            user,
                            previous.title_id,
                            previous.season_number,
                            previous.episode_number,
                            selected_release=selected,
                        )
                        self.release_choices.pop(callback_data.job, None)
                        await callback.answer("Раздача добавлена в очередь")
                else:
                    await self.handle(user, callback_data)
                    await callback.answer()
            except Refused as e:
                if isinstance(
                    callback_data, (Control, ReleaseChoice, AudioTrackChoice)
                ):
                    await callback.answer(
                        "Кнопка устарела" if str(e) == "stale" else failure(str(e)),
                        show_alert=True,
                    )
                else:
                    await msg.answer(failure(str(e)))
            except ClientError, AttemptFailed, TimeoutError, ValueError, OSError:
                await msg.answer(failure("service"))
            finally:
                self.requests.discard(key)

        return router
