"""Local Telegram Bot API client and guarded polling lifetime."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from aiogram import Bot, Dispatcher
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.client.telegram import TelegramAPIServer
from aiogram.dispatcher.dispatcher import DEFAULT_BACKOFF_CONFIG
from aiogram.utils.backoff import BackoffConfig

from app.config.settings import Telegram


@asynccontextmanager
async def open_telegram(settings: Telegram) -> AsyncIterator[Bot]:
    api = TelegramAPIServer.from_base(settings.api_url.rstrip("/"), is_local=True)
    session = AiohttpSession(api=api)
    try:
        yield Bot(token=settings.bot_token.get_secret_value(), session=session)
    finally:
        await session.close()


class TelegramPolling:
    """Own at most one consumer; intake stays disabled until explicitly enabled."""

    def __init__(
        self, bot: Bot, dispatcher: Dispatcher, *, access_controls_ready: bool = False
    ) -> None:
        self._bot = bot
        self._dispatcher = dispatcher
        self._enabled = access_controls_ready
        self._running = False

    async def run(self, *, backoff: BackoffConfig | None = None) -> None:
        if not self._enabled:
            raise RuntimeError("Telegram intake requires access controls")
        if self._running:
            raise RuntimeError("Telegram polling is already running")
        self._running = True
        try:
            task = asyncio.create_task(
                self._dispatcher.start_polling(
                    self._bot,
                    handle_signals=False,
                    close_bot_session=False,
                    backoff_config=backoff or DEFAULT_BACKOFF_CONFIG,
                )
            )
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                try:
                    await self._dispatcher.stop_polling()
                except RuntimeError:
                    task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                raise
        finally:
            self._running = False
