import time
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from aiogram.types import InlineKeyboardMarkup
from aiohttp import ClientSession, web
from aiohttp.test_utils import TestServer
from fakeredis.aioredis import FakeRedis
from pydantic import SecretStr, ValidationError
from sqlalchemy import select

from app.database import Base, open_database
from app.discovery import Discovery, description, menu, successor
from app.library import Library
from app.matching import File, Target, select_file
from app.metadata_cache import MetadataCache
from app.models import History, Title
from app.navigation import Copy, Nav, Navigation, Origin, RequestVideo, local_time
from app.prowlarr import NoEligibleSource, Prowlarr
from app.redis_client import RedisClient
from app.tmdb import Episode, Movie, Results, Season, SeasonDetails, Series, Tmdb


@pytest.mark.asyncio
async def test_context_and_copy() -> None:
    async with FakeRedis() as raw:
        redis = RedisClient(raw)
        nav = Navigation(redis)
        for i in [1, 2]:
            await nav.save(1, i, Origin(query=str(i), page=i))
        assert await nav.load(2, 1) is None
        assert await raw.ttl("nav:1:1") in (86399, 86400)
        await raw.delete("nav:1:1")
        assert await nav.load(1, 1) is None
        assert await nav.load(1, 2) == Origin(query="2", page=2)
        copy = Copy(redis, 1, draw=lambda: 0)
        first = await copy.render(1, "menu", "hello")
        assert first != "hello"
        assert await copy.render(1, "wish", "hello") == "hello"
        assert await raw.ttl("copy:1") in (1799, 1800)
        await raw.delete("copy:1")
        assert await copy.render(2, "menu", "hello") == "hello"
        assert await copy.render(1, "error", "hello") == "hello"
        assert await copy.render(1, "greeting", "hello") not in (first, "hello")
    assert local_time(datetime(2025, 1, 1, tzinfo=UTC)).endswith("05:00")


@pytest.mark.asyncio
async def test_search_pages_and_cards() -> None:
    api = AsyncMock()
    api.search.return_value = Results.model_validate(
        {
            "total_pages": 1,
            "total_results": 12,
            "results": [
                {"media_type": "movie", "title": str(i), "id": i} for i in range(1, 13)
            ],
        }
    )
    d = Discovery(api, AsyncMock(), AsyncMock(), AsyncMock())
    msg = AsyncMock()
    msg.message_id = 1
    for page, size in [(1, 5), (2, 5), (3, 2), (2, 5)]:
        await d.search(msg, 1, "query", page, True)
        markup: InlineKeyboardMarkup = msg.edit_text.await_args.kwargs["reply_markup"]
        assert len(markup.inline_keyboard) == size + 2
        first = Nav.unpack(markup.inline_keyboard[0][0].callback_data or "")
        assert first.page == page and first.title == (page - 1) * 5 + 1
    api.search.return_value = Results(total_pages=0, total_results=0, results=[])
    await d.search(msg, 1, "empty", 1, True)
    assert "изменить" in msg.edit_text.await_args.args[0]
    assert [len(row) for row in menu()] == [1, 2]
    assert "…" in description(Movie(id=1, title="Title", overview="a" * 900))
    with pytest.raises(ValidationError):
        Results.model_validate(
            {
                "results": [{"media_type": "movie", "id": 1}],
                "total_results": 1,
                "total_pages": 1,
            }
        )


@pytest.mark.asyncio
async def test_personal_lists_and_episodes(tmp_path: Path) -> None:
    item = Series(
        id=10,
        name="Show",
        seasons=[Season(season_number=i, episode_count=25) for i in (0, 2, 1)],
    )
    path = tmp_path / "test.sqlite"
    async with open_database(path) as db:
        async with db.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        lib = Library(db.sessions)
        for desired in [True, True, False, True]:
            assert (await lib.card(1, item, desired))[0] == desired
        async with db.sessions.begin() as s:
            uid = await s.scalar(select(Title.id))
            for i, num in enumerate([5, 2]):
                s.add(
                    History(
                        user_id=1,
                        title_id=uid,
                        season_number=1,
                        episode_number=num,
                        delivered_at=datetime.now(UTC) + timedelta(days=i),
                    )
                )
    async with open_database(path) as db:
        lib = Library(db.sessions)
        assert len(await lib.page(1, True, 1)) == 1
        assert not await lib.page(2, False, 1)
        await lib.clear(1, confirmed=False)
        assert await lib.card(1, item) == (True, [(1, 2), (1, 5)])
        api = AsyncMock()
        api.title.return_value = item
        api.season.return_value = SeasonDetails(
            season_number=1,
            episodes=[
                Episode(episode_number=i, air_date=date.max if i == 4 else date.min)
                for i in range(1, 26)
            ],
        )
        d = Discovery(api, lib, AsyncMock(), AsyncMock())
        msg = AsyncMock()
        for action in ("card", "seasons", "episodes"):
            n = Nav(action="card", kind="tv", title=10, season=1, page=2).model_copy(
                update={"action": action}
            )
            await d.detail(msg, 1, n)
            rows = msg.edit_text.await_args.kwargs["reply_markup"].inline_keyboard
            if action == "card":
                assert "1 / 3" in rows[1][0].text
            elif action == "seasons":
                assert "Спец" in rows[2][0].text
            else:
                assert (
                    len(rows[0]) == 3
                    and rows[0][1].text == "✅2"
                    and rows[1][0].text == "🔒4"
                )
                await d.detail(msg, 1, Nav.unpack(rows[8][0].callback_data))
                assert (
                    msg.edit_text.await_args.kwargs["reply_markup"]
                    .inline_keyboard[0][0]
                    .text
                    == "25"
                )
        assert await successor(api, item, (1, 25), date.today()) == RequestVideo(
            title=10, season=2, episode=1
        )
        assert await successor(api, item, (2, 25), date.today()) is None
        await lib.clear(1, confirmed=True)
        assert await lib.card(1, item) == (True, [])


@pytest.mark.asyncio
async def test_http_reads(monkeypatch: pytest.MonkeyPatch) -> None:
    app = web.Application()
    calls = []

    async def handler(req: web.Request) -> web.Response:
        calls.append(req.path)
        if req.path.endswith("indexer"):
            return web.json_response([{"id": i, "enable": True} for i in (1, 2)])
        if req.path.endswith("search"):
            return web.json_response(
                [
                    {"indexerId": i, "guid": "abc", "protocol": "torrent", "title": "A"}
                    for i in (1, 2)
                ]
            )
        if req.path.endswith("multi"):
            return web.json_response(
                {
                    "total_results": 2,
                    "total_pages": 1,
                    "results": [
                        {"id": 1, "media_type": "tv", "name": "A", "extra": 3},
                        {"media_type": "movie", "id": 2, "title": "B"},
                    ],
                }
            )
        if "episode" in req.path:
            return web.json_response({"episode_number": 1})
        if "season" in req.path:
            return web.json_response({"season_number": 0, "episodes": []})
        return web.json_response({"id": 1, "name": "Show", "title": "Movie"})

    app.router.add_get("/{path:.*}", handler)
    async with (
        TestServer(app) as server,
        ClientSession(base_url=server.make_url("/")) as session,
        FakeRedis() as raw,
    ):
        redis = RedisClient(raw)
        monkeypatch.setattr(
            redis,
            "memory",
            AsyncMock(return_value={"maxmemory": 100, "used_memory": 10}),
        )
        api = Tmdb(session, SecretStr("dummy"), MetadataCache(redis))
        for _ in range(2):
            assert len((await api.search("Привет")).results) == 2
            assert isinstance(await api.title("movie", 1), Movie)
            assert isinstance(await api.title("tv", 1), Series)
            assert (await api.season(1, 0)).season_number == 0
            assert (await api.episode(1, 0, 1)).episode_number == 1
        assert len(calls) == 5
        p = Prowlarr(session, lambda s, q: s.id == 1)
        assert [r.indexerId for r in await p.search("A", time.monotonic() + 10)] == [1]
        with pytest.raises(NoEligibleSource):
            await Prowlarr(session, lambda s, q: False).search(
                "A", time.monotonic() + 10
            )


def test_matching() -> None:
    movie = Target(("Film",), 2020)
    files = [File("Film.mp4", 99)]
    for year in (None, 1990):
        assert select_file(movie, "Film", "movie", year, files) is None
    assert select_file(movie, "Film", "movie", 2020, files) == files[0]
    target = Target(("Show", "Шоу"), 2020, 0, 2, 2021)
    pack = [
        File("S00E02.mkv", 1700000000),
        File("S00E01.mkv", 23300000000),
        File("Extras/S00E02.mkv", 20),
    ]
    assert select_file(target, "Шоу", "series", 2021, pack) == pack[0]
    assert select_file(target, "Show", "series", 2021, pack + pack) is None
