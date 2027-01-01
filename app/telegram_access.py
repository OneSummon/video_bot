"""Private-chat authorization and owner test-mode commands."""

from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware, Dispatcher, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, ChatMemberUpdated, Message, TelegramObject

from app.access import AccessController, Role
from app.access_alerts import AccessAlerts, AccessAttempt, Interaction


class AccessMiddleware(BaseMiddleware):
    def __init__(self, access: AccessController, alerts: AccessAlerts) -> None:
        self._access = access
        self._alerts = alerts

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        if isinstance(event, Message):
            chat = event.chat
            user = event.from_user
            words = (event.text or event.caption or "").split(maxsplit=1)
            command = words[0].split("@")[0] if words else ""
            interaction = (
                Interaction.COMMAND if command.startswith("/") else Interaction.MESSAGE
            )
        elif isinstance(event, CallbackQuery):
            if event.message is None:
                return None
            chat = event.message.chat
            user = event.from_user
            command = ""
            interaction = Interaction.CALLBACK
        else:
            return None
        if chat.type != "private" or user is None or chat.id != user.id:
            return None
        role = self._access.identity.role(user.id)
        if role is Role.OUTSIDER:
            await self._alerts.record(
                AccessAttempt(
                    user.id, interaction, user.username, user.first_name, user.last_name
                )
            )
            return None
        owner_command = command in {"/test_on", "/test_off", "/test_status"}
        if owner_command:
            if role is not Role.OWNER:
                return None
        elif not await self._access.may_use(user.id):
            return None
        data["access"] = self._access
        return await handler(event, data)


def access_router(access: AccessController, alerts: AccessAlerts) -> Router:
    router = Router(name="access")

    @router.message(Command("test_on"))
    async def test_on(message: Message) -> None:
        if message.from_user is None:
            return
        parts = (message.text or message.caption or "").split()
        try:
            if len(parts) > 2:
                raise ValueError("too many arguments")
            status = await access.activate(
                message.from_user.id, parts[1] if len(parts) == 2 else None
            )
        except ValueError:
            await message.answer("Укажите допустимое количество целых минут.")
            return
        await message.answer(
            f"Тестовый доступ включён на {int(status.remaining_seconds // 60)} мин."
        )

    @router.message(Command("test_off"))
    async def test_off(message: Message) -> None:
        if message.from_user is None:
            return
        await access.deactivate(message.from_user.id)
        await message.answer("Тестовый доступ выключен.")

    @router.message(Command("test_status"))
    async def test_status(message: Message) -> None:
        if message.from_user is None:
            return
        status = await access.status(message.from_user.id)
        text = (
            f"Тестовый доступ включён. Осталось {int(status.remaining_seconds)} сек."
            if status.enabled
            else "Тестовый доступ выключен."
        )
        await message.answer(text)

    @router.my_chat_member()
    async def leave_group(event: ChatMemberUpdated) -> None:
        if event.chat.type not in {"group", "supergroup"}:
            return
        if event.new_chat_member.status not in {
            "member",
            "administrator",
            "restricted",
        }:
            return
        if event.bot is None:
            return
        await event.bot.leave_chat(event.chat.id)
        await event.bot.send_message(
            access.identity.owner_user_id, "Бот добавлен в группу и покинул её."
        )

    return router


def install_access(
    dispatcher: Dispatcher, access: AccessController, alerts: AccessAlerts
) -> None:
    """Install the guard on the dispatcher before adding feature routers."""
    middleware = AccessMiddleware(access, alerts)
    dispatcher.message.outer_middleware(middleware)
    dispatcher.callback_query.outer_middleware(middleware)
    dispatcher.include_router(access_router(access, alerts))
