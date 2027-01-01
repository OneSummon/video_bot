"""Russian private discovery screens."""

from datetime import date, datetime
from itertools import batched
from math import ceil

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import CommandStart
from aiogram.filters.callback_data import CallbackData
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardMarkup,
    LinkPreviewOptions,
    Message,
    Video,
)
from aiogram.types import InlineKeyboardButton as Button
from aiohttp import ClientError
from sqlalchemy.exc import SQLAlchemyError

from app.library import Library
from app.navigation import HOME, LOCAL, Copy, Nav, Navigation, Origin, RequestVideo
from app.tmdb import Episode, FilmHit, Movie, Person, Series, Tmdb, TvHit

type Rows = list[list[Button]]


def button(label: str, target: CallbackData) -> Button:
    return Button(text=label, callback_data=target.pack())


def home() -> Button:
    return button("🏠 Главная", Nav(action="home"))


def menu() -> Rows:
    return [
        [button("🔍 Поиск по названию", Nav(action="search"))],
        [
            button("⭐ Избранное", Nav(action="favorites")),
            button("📜 История", Nav(action="history")),
        ],
    ]


def pager(nav: Nav, page: int, more: bool, total: int | None = None) -> Rows:
    row = []
    if page > 1:
        row.append(button("←", nav.model_copy(update={"page": page - 1})))
    row.append(button(f"{page} / {total}" if total else str(page), Nav(action="noop")))
    if more:
        row.append(button("→", nav.model_copy(update={"page": page + 1})))
    return [row]


def label(tv: bool, name: str, year: int | None) -> str:
    return ("Сериал" if tv else "Фильм") + " · " + name + (f" ({year})" if year else "")


def description(item: Movie | Series) -> str:
    lines = []
    if isinstance(item, Movie):
        name, original, start, duration = (
            item.title,
            item.original_title,
            item.release_date,
            item.runtime,
        )
    else:
        name, original, start = item.name, item.original_name, item.first_air_date
        duration = next(iter(item.episode_run_time), None)
    years = str(start.year) if start else ""
    if isinstance(item, Series) and start:
        if item.in_production:
            years += " — н. в."
        elif item.last_air_date:
            years += f" — {item.last_air_date.year}"
    lines.append(label(isinstance(item, Series), name, None))
    if original and original != name:
        lines.append(original)
    lines.append(years)
    if item.vote_average is not None:
        lines.append(f"TMDB · {item.vote_average:.1f}")
    for group in (item.production_countries, item.genres):
        lines.append(", ".join(v.name for v in group))
    if isinstance(item, Series):
        if item.status:
            lines.append(
                {
                    "Returning Series": "Выходит",
                    "Ended": "Завершён",
                    "Canceled": "Отменён",
                    "In Production": "Снимается",
                    "Planned": "Запланирован",
                    "Pilot": "Пилот",
                }.get(item.status, item.status)
            )
        if item.number_of_seasons is not None:
            lines.append(f"Сезонов: {item.number_of_seasons}")
        if item.number_of_episodes is not None:
            lines.append(f"Серий: {item.number_of_episodes}")
    if duration:
        lines.append(f"{duration} мин.")
    if item.overview:
        lines.append(item.overview[:700] + ("…" if len(item.overview) > 700 else ""))
    return "\n".join(filter(None, lines))


def released(ep: Episode, today: date) -> bool:
    return ep.air_date is not None and ep.air_date <= today


async def successor(
    api: Tmdb, item: Series, last: tuple[int, int], today: date
) -> RequestVideo | None:
    season, episode = last
    if not season:
        return None
    for entry in sorted(item.seasons, key=lambda v: v.season_number):
        number = entry.season_number
        if number < season or not entry.episode_count:
            continue
        target = episode + 1 if number == season else 1
        if target > entry.episode_count:
            continue
        details = await api.season(item.id, number)
        if any(
            e.episode_number == target and released(e, today) for e in details.episodes
        ):
            return RequestVideo(title=item.id, season=number, episode=target)
        break
    return None


async def show(
    msg: Message, text: str, rows: Rows, edit: bool = True, poster: str | None = None
) -> Message:
    preview = (
        LinkPreviewOptions(
            url="https://image.tmdb.org/t/p/w500" + poster,
            prefer_large_media=True,
            show_above_text=True,
        )
        if poster
        else LinkPreviewOptions(is_disabled=True)
    )
    markup = InlineKeyboardMarkup(inline_keyboard=rows)
    if not edit or isinstance(msg.video, Video):
        return await msg.answer(text, reply_markup=markup, link_preview_options=preview)
    await msg.edit_text(text, reply_markup=markup, link_preview_options=preview)
    return msg


class Discovery:
    def __init__(
        self, api: Tmdb, library: Library, nav: Navigation, copy: Copy
    ) -> None:
        self.api = api
        self.library = library
        self.nav = nav
        self.copy = copy

    async def search(
        self, msg: Message, user: int, query: str, page: int, edit: bool
    ) -> None:
        # TMDB multi-search mixes people into its upstream pages.
        hits: list[FilmHit | TvHit] = []
        upstream = 1
        while True:
            data = await self.api.search(query, upstream)
            hits.extend(v for v in data.results if not isinstance(v, Person))
            if upstream >= data.total_pages or len(hits) > page * 5 or not data.results:
                break
            upstream += 1
        count = (
            len(hits)
            if upstream >= data.total_pages
            else await self.api.title_count(query)
        )
        rows: Rows = []
        for hit in hits[(page - 1) * 5 : page * 5]:
            name, when = (
                (hit.title, hit.release_date)
                if isinstance(hit, Movie)
                else (hit.name, hit.first_air_date)
            )
            rows.append(
                [
                    button(
                        label(
                            isinstance(hit, Series), name, when.year if when else None
                        ),
                        Nav(
                            action="card", kind=hit.media_type, title=hit.id, page=page
                        ),
                    )
                ]
            )
        if not rows:
            await show(
                msg, "Ничего не нашлось. Попробуй изменить запрос.", menu(), edit
            )
            return
        rows.extend(
            pager(Nav(action="results"), page, len(hits) > page * 5, ceil(count / 5))
        )
        rows.append([home()])
        result = await show(msg, f"Найдено: {count}", rows, edit)
        await self.nav.save(user, result.message_id, Origin(query=query, page=page))

    async def personal(self, msg: Message, user: int, n: Nav) -> None:
        history = n.action == "history"
        titles = await self.library.page(user, history, n.page)
        rows: Rows = []
        for t in titles[:5]:
            tv = t.media_type == "series"
            rows.append(
                [
                    button(
                        label(
                            tv,
                            t.localized_title or t.original_title or "Без названия",
                            t.release_year,
                        ),
                        Nav(
                            action="card",
                            title=t.tmdb_id,
                            kind="tv" if tv else "movie",
                            origin="history" if history else "favorites",
                            page=n.page,
                        ),
                    )
                ]
            )
        if titles:
            rows.extend(pager(n, n.page, len(titles) > 5))
            if history:
                rows.append([button("Очистить историю", Nav(action="clear"))])
        rows.append([home()])
        await show(
            msg,
            ("📜 История" if history else "⭐ Избранное")
            + ("" if titles else " пока пуста"),
            rows,
        )

    async def detail(self, msg: Message, user: int, n: Nav) -> None:
        item = await self.api.title(n.kind, n.title)
        saved, marks = await self.library.card(
            user, item, {"add": True, "remove": False}.get(n.action)
        )
        rows: Rows = []
        today = datetime.now(LOCAL).date()
        if isinstance(item, Series) and n.action == "seasons":
            for s in sorted(
                item.seasons, key=lambda v: (v.season_number == 0, v.season_number)
            ):
                name = f"Сезон {s.season_number}" if s.season_number else "Спецвыпуски"
                rows.append(
                    [
                        button(
                            f"{name} · {s.episode_count}",
                            n.model_copy(
                                update={
                                    "action": "episodes",
                                    "season": s.season_number,
                                    "offset": 1,
                                }
                            ),
                        )
                    ]
                )
            rows.append(
                [button("Назад", n.model_copy(update={"action": "card"})), home()]
            )
            await show(msg, item.name, rows)
            return
        if isinstance(item, Series) and n.action == "episodes":
            eps = sorted(
                (await self.api.season(item.id, n.season)).episodes,
                key=lambda e: e.episode_number,
            )
            buttons = []
            for ep in eps[(n.offset - 1) * 24 : n.offset * 24]:
                num = ep.episode_number
                available = released(ep, today)
                mark = (
                    "🔒" if not available else "✅" if (n.season, num) in marks else ""
                )
                buttons.append(
                    button(
                        f"{mark}{num}",
                        RequestVideo(title=item.id, season=n.season, episode=num)
                        if available
                        else Nav(action="locked"),
                    )
                )
            rows.extend(list(group) for group in batched(buttons, 3, strict=False))
            for delta, symbol in [(-1, "←"), (1, "→")]:
                if 1 <= n.offset + delta <= ceil(len(eps) / 24):
                    rows.append(
                        [
                            button(
                                symbol,
                                n.model_copy(update={"offset": n.offset + delta}),
                            )
                        ]
                    )
            rows.append(
                [
                    button("Сезоны", n.model_copy(update={"action": "seasons"})),
                    home(),
                ]
            )
            await show(msg, f"{item.name} · Страница {n.offset}", rows)
            return
        text = description(item)
        if isinstance(item, Movie):
            rows.append([button("Получить фильм", RequestVideo(title=item.id))])
        else:
            rows.append(
                [button("Выбрать сезон", n.model_copy(update={"action": "seasons"}))]
            )
            if marks:
                text += f"\nСезон {marks[0][0]}, серия {marks[0][1]} · доставлено"  # noqa: RUF001
                following = await successor(self.api, item, marks[0], today)
                if following:
                    rows.append(
                        [
                            button(
                                f"Далее · {following.season} / {following.episode}",
                                following,
                            )
                        ]
                    )
        rows.append(
            [
                button(
                    "Убрать из избранного" if saved else "⭐ Добавить в избранное",
                    n.model_copy(update={"action": "remove" if saved else "add"}),
                )
            ]
        )
        rows.append([button("Назад", Nav(action=n.origin, page=n.page)), home()])
        await show(msg, text, rows, poster=item.poster_path)

    def router(self) -> Router:
        router = Router()

        @router.message(CommandStart())
        async def start(message: Message) -> None:
            await show(
                message,
                await self.copy.render(message.chat.id, "greeting", HOME),
                menu(),
                False,
            )

        @router.message(F.text)
        async def title(message: Message) -> None:
            query = (message.text or "").strip()
            if query and not query.startswith("/"):
                try:
                    await self.search(message, message.chat.id, query, 1, False)
                except ClientError, TimeoutError, ValueError:
                    await message.answer("Поиск временно недоступен. Попробуй позже.")

        @router.callback_query(Nav.filter())
        async def navigate(callback: CallbackQuery, callback_data: Nav) -> None:
            msg = callback.message
            user = callback.from_user.id
            n = callback_data
            if not isinstance(msg, Message) or msg.chat.id != user:
                await callback.answer("Меню устарело")
                return
            if not msg.reply_markup or not any(
                b.callback_data == callback.data
                for row in msg.reply_markup.inline_keyboard
                for b in row
            ):
                await callback.answer("Меню устарело")
                return
            if n.action in {"noop", "locked"}:
                await callback.answer(
                    "Серия ещё не вышла" if n.action == "locked" else None
                )
                return
            origin = None
            if n.action == "results":
                origin = await self.nav.load(user, msg.message_id)
                if not origin:
                    await callback.answer("Повтори поиск, пожалуйста")
                    try:
                        await msg.edit_reply_markup(reply_markup=None)
                    except TelegramBadRequest:
                        return
                    return
            if n.action == "confirm" and msg.text != "Очистить историю?":
                await callback.answer("Меню устарело")
                return
            await callback.answer()
            try:
                if origin:
                    await self.search(msg, user, origin.query, n.page, True)
                elif n.action == "home":
                    await show(msg, await self.copy.render(user, "menu", HOME), menu())
                elif n.action == "search":
                    await show(
                        msg, "Отправь название фильма или сериала 👇", [[home()]]
                    )
                elif n.action == "clear":
                    await show(
                        msg,
                        "Очистить историю?",
                        [
                            [
                                button("Да", Nav(action="confirm")),
                                button("Нет", Nav(action="history")),
                            ]
                        ],
                    )
                elif n.action == "confirm":
                    await self.library.clear(user, confirmed=True)
                    await self.personal(msg, user, Nav(action="history"))
                elif n.action in {"favorites", "history"}:
                    await self.personal(msg, user, n)
                else:
                    await self.detail(msg, user, n)
            except ClientError, TimeoutError, ValueError, SQLAlchemyError:
                await msg.answer("Сервис временно недоступен. Попробуй позже.")

        return router
