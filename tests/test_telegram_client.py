"""Polling against an isolated fake Telegram API."""

import asyncio

import pytest
from aiogram import Dispatcher
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.utils.backoff import BackoffConfig
from aiohttp import web
from aiohttp.test_utils import TestServer
from pydantic import SecretStr

from app.config.settings import Telegram
from app.telegram_client import TelegramPolling, open_telegram


@pytest.mark.asyncio
async def test_polling_reconnects_and_owns_one_consumer() -> None:
    connected = asyncio.Event()
    release = asyncio.Event()
    calls = 0

    async def api(request: web.Request) -> web.Response:
        nonlocal calls
        method = request.match_info["method"]
        if method == "getMe":
            flags = (
                "can_join_groups",
                "can_read_all_group_messages",
                "supports_guest_queries",
                "supports_inline_queries",
                "needs_inline_query_location",
                "can_connect_to_business",
                "has_main_web_app",
                "has_topics_enabled",
                "allows_users_to_create_topics",
                "has_topic_sidebar",
                "can_manage_bots",
                "supports_join_request_queries",
            )
            return web.json_response(
                {
                    "ok": True,
                    "result": {
                        "id": 123456,
                        "is_bot": True,
                        "first_name": "Test",
                        "username": "fake_bot",
                        **dict.fromkeys(flags, False),
                    },
                }
            )
        if method == "getUpdates":
            calls += 1
            if calls == 1:
                return web.Response(status=502)
            connected.set()
            await release.wait()
            return web.json_response({"ok": True, "result": []})
        return web.json_response({"ok": True, "result": True})

    app = web.Application()
    app.router.add_post("/bot{token}/{method}", api)
    async with TestServer(app) as server:
        settings = Telegram(
            bot_token=SecretStr("123456:placeholder"),
            primary_user_id=1,
            owner_user_id=2,
            api_url=str(server.make_url("/")),
        )
        async with open_telegram(settings) as bot:
            disabled = TelegramPolling(bot, Dispatcher())
            with pytest.raises(RuntimeError, match="access controls"):
                await disabled.run()
            polling = TelegramPolling(bot, Dispatcher(), access_controls_ready=True)
            task = asyncio.create_task(
                polling.run(
                    backoff=BackoffConfig(
                        min_delay=0.01, max_delay=0.02, factor=2, jitter=0
                    )
                )
            )
            try:
                await asyncio.wait_for(connected.wait(), 3)
                with pytest.raises(RuntimeError, match="already running"):
                    await polling.run()
            finally:
                task.cancel()
                release.set()
                with pytest.raises(asyncio.CancelledError):
                    await task
        assert isinstance(bot.session, AiohttpSession)
        assert bot.session._session is None or bot.session._session.closed
    assert calls >= 2
