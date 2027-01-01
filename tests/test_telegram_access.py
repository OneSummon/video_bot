"""Authorization at the Telegram update boundary."""

from datetime import datetime
from unittest.mock import AsyncMock

import pytest
from aiogram.types import Chat, Message, User
from pydantic import SecretStr

from app.access import AccessController
from app.config.settings import Telegram
from app.telegram_access import AccessMiddleware


@pytest.mark.asyncio
async def test_private_access_and_owner_commands() -> None:
    access = AccessController(
        Telegram(bot_token=SecretStr("token"), primary_user_id=1, owner_user_id=2),
        AsyncMock(),
    )
    alerts = AsyncMock()
    middleware = AccessMiddleware(access, alerts)
    handler = AsyncMock(return_value="handled")

    def message(user_id: int, text: str, chat_type: str = "private") -> Message:
        return Message(
            message_id=1,
            date=datetime.now(),
            chat=Chat(id=user_id, type=chat_type),
            from_user=User(id=user_id, is_bot=False, first_name="Person"),
            text=text,
        )

    assert await middleware(handler, message(1, "hello"), {}) == "handled"
    assert await middleware(handler, message(2, "hello"), {}) is None
    assert await middleware(handler, message(2, "/test_on"), {}) == "handled"
    assert await middleware(handler, message(1, "/test_on"), {}) is None
    assert await middleware(handler, message(3, "hello"), {}) is None
    alerts.record.assert_awaited_once()
    assert await middleware(handler, message(3, "hello", "group"), {}) is None
    alerts.record.assert_awaited_once()


@pytest.mark.asyncio
async def test_guard_applies_to_feature_router() -> None:
    from aiogram import Bot, Dispatcher, Router
    from aiogram.types import Update

    from app.telegram_access import install_access

    access = AccessController(
        Telegram(
            bot_token=SecretStr("123456:token"), primary_user_id=1, owner_user_id=2
        ),
        AsyncMock(),
    )
    alerts = AsyncMock()
    dispatcher = Dispatcher()
    install_access(dispatcher, access, alerts)
    router = Router()
    received = AsyncMock()

    @router.message()
    async def feature(message: Message) -> None:
        await received(message.from_user.id if message.from_user else None)

    dispatcher.include_router(router)
    bot = Bot("123456:token")
    try:
        for user_id in (1, 3):
            update = Update(
                update_id=user_id,
                message=Message(
                    message_id=user_id,
                    date=datetime.now(),
                    chat=Chat(id=user_id, type="private"),
                    from_user=User(id=user_id, is_bot=False, first_name="Person"),
                    text="hello",
                ),
            )
            await dispatcher.feed_update(bot, update)
    finally:
        await bot.session.close()
    received.assert_awaited_once_with(1)
    alerts.record.assert_awaited_once()


@pytest.mark.asyncio
async def test_bot_updates(monkeypatch: pytest.MonkeyPatch) -> None:
    from aiogram import Bot, Dispatcher
    from aiogram.types import Update
    from fakeredis.aioredis import FakeRedis

    from app.discovery import Discovery
    from app.navigation import Copy, Nav, Navigation
    from app.redis_client import RedisClient
    from app.telegram_access import install_access

    access = AccessController(
        Telegram(bot_token=SecretStr("dummy"), primary_user_id=1, owner_user_id=2),
        AsyncMock(),
    )
    alerts = AsyncMock()
    dispatcher = Dispatcher()
    install_access(dispatcher, access, alerts)
    async with FakeRedis() as raw, Bot("123456:token") as bot:
        redis = RedisClient(raw)
        dispatcher.include_router(
            Discovery(
                AsyncMock(), AsyncMock(), Navigation(redis), Copy(redis, 1, 0)
            ).router()
        )
        send = AsyncMock(return_value=True)
        monkeypatch.setattr(bot.session, "make_request", send)
        owner = {"id": 2, "is_bot": False, "first_name": "Owner"}
        message = {
            "date": 100,
            "message_id": 4,
            "chat": {"id": 2, "type": "private"},
            "from": owner,
        }

        async def feed(**payload: object) -> None:
            await dispatcher.feed_update(
                bot, Update.model_validate({"update_id": 1, **payload})
            )

        for command in ["/test_on 30", "/test_on x", "/test_status", "/start"]:
            await feed(message={**message, "text": command})
        assert (await access.status(2)).enabled
        assert "Привет" in send.await_args_list[-1].args[1].text
        data = Nav(action="results", page=2).pack()
        msg = {
            **message,
            "reply_markup": {
                "inline_keyboard": [[{"text": "next", "callback_data": data}]]
            },
        }
        callback = {
            "id": "1",
            "chat_instance": "a",
            "from": owner,
            "data": data,
            "message": msg,
        }
        await feed(callback_query=callback)
        assert send.await_args_list[-2].args[1].text == "Повтори поиск, пожалуйста"
        assert send.await_args_list[-1].args[1].reply_markup is None
        await feed(
            callback_query={
                **callback,
                "from": {**owner, "id": 3},
                "message": {**msg, "chat": {"id": 3, "type": "private"}},
            }
        )
        alerts.record.assert_awaited_once()
        await feed(message={**message, "text": "/test_off"})
        assert not (await access.status(2)).enabled
        await feed(
            my_chat_member={
                "chat": {"type": "supergroup", "id": -10},
                "date": 100,
                "from": owner,
                "old_chat_member": {"status": "left", "user": owner},
                "new_chat_member": {"status": "member", "user": owner},
            }
        )
        assert send.await_args_list[-2].args[1].chat_id == -10
        assert send.await_args_list[-1].args[1].chat_id == 2
