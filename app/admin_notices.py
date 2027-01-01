"""Owner-only technical notifications with Redis-backed suppression."""

import asyncio
from collections.abc import Awaitable, Callable
from enum import StrEnum

from redis.asyncio import Redis
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import TimeoutError as RedisTimeoutError

from app.redis_client import RedisUnavailable


class Component(StrEnum):
    TMDB = "tmdb"
    PROWLARR = "prowlarr"
    QBITTORRENT = "qbittorrent"
    TELEGRAM = "telegram"
    REDIS = "redis"
    SQLITE = "sqlite"
    STORAGE = "storage"
    APPLICATION = "application"


class Failure(StrEnum):
    UNAVAILABLE = "unavailable"
    MEMORY_HIGH = "memory_high"
    DISK_LOW = "disk_low"
    CLEANUP = "cleanup"
    UNHANDLED = "unhandled"
    ATTEMPTS = "attempts"
    BACKUP = "backup"


class Lifecycle(StrEnum):
    STARTUP = "startup"
    SHUTDOWN = "shutdown"
    CRASH_RECOVERY = "crash_recovery"


_LIFECYCLE_TEXT = {
    Lifecycle.STARTUP: "✅ Приложение запущено.",
    Lifecycle.SHUTDOWN: "Приложение останавливается.",
    Lifecycle.CRASH_RECOVERY: "Приложение восстановлено после сбоя.",
}


_REASONS = {
    Failure.UNAVAILABLE: "недоступен",
    Failure.MEMORY_HIGH: "мало свободной памяти",
    Failure.DISK_LOW: "недостаточно места",
    Failure.CLEANUP: "ошибка очистки",
    Failure.UNHANDLED: "внутренняя ошибка",
    Failure.ATTEMPTS: "исчерпаны попытки",
    Failure.BACKUP: "ошибка резервного копирования",
}

Sender = Callable[[int, str], Awaitable[object]]


class NoticeStore:
    def __init__(self, client: Redis) -> None:
        self._client = client

    @staticmethod
    def _key(component: Component, failure: Failure) -> str:
        return f"alerts:technical:{component.value}:{failure.value}"

    async def claim(self, component: Component, failure: Failure) -> bool:
        try:
            return bool(
                await self._client.set(
                    self._key(component, failure), b"1", nx=True, ex=1800
                )
            )
        except (RedisConnectionError, RedisTimeoutError) as error:
            raise RedisUnavailable("Redis unavailable") from error

    async def clear(self, component: Component, failure: Failure) -> None:
        try:
            await self._client.delete(self._key(component, failure))
        except (RedisConnectionError, RedisTimeoutError) as error:
            raise RedisUnavailable("Redis unavailable") from error


class AdminNotices:
    def __init__(self, owner_id: int, send: Sender, store: NoticeStore) -> None:
        if owner_id <= 0:
            raise ValueError("invalid owner ID")
        self._owner_id = owner_id
        self._send = send
        self._store = store
        self._connected = True
        self._redis_down = False
        self._faults: set[tuple[Component, Failure]] = set()
        self._pending: list[tuple[bool, Component, Failure] | Lifecycle] = []
        self._lock = asyncio.Lock()

    async def failure(self, component: Component, failure: Failure) -> None:
        component, failure = Component(component), Failure(failure)
        async with self._lock:
            if not self._connected:
                self._enqueue(False, component, failure)
                return
            await self._deliver(False, component, failure)

    async def recovered(self, component: Component, failure: Failure) -> None:
        component, failure = Component(component), Failure(failure)
        async with self._lock:
            if not self._connected:
                self._enqueue(True, component, failure)
                return
            await self._deliver(True, component, failure)

    async def telegram_disconnected(self) -> None:
        async with self._lock:
            if self._connected:
                self._connected = False
                self._enqueue(False, Component.TELEGRAM, Failure.UNAVAILABLE)

    async def lifecycle(self, event: Lifecycle) -> None:
        event = Lifecycle(event)
        async with self._lock:
            if not self._connected:
                self._pending.append(event)
                return
            await self._send(self._owner_id, _LIFECYCLE_TEXT[event])

    async def telegram_reconnected(self) -> None:
        async with self._lock:
            if not self._connected:
                self._enqueue(True, Component.TELEGRAM, Failure.UNAVAILABLE)
                self._connected = True
            while self._pending:
                entry = self._pending[0]
                if isinstance(entry, Lifecycle):
                    await self._send(self._owner_id, _LIFECYCLE_TEXT[entry])
                else:
                    recovery, component, failure = entry
                    await self._deliver(recovery, component, failure)
                self._pending.pop(0)

    def _enqueue(self, recovery: bool, component: Component, failure: Failure) -> None:
        for entry in reversed(self._pending):
            if isinstance(entry, tuple) and entry[1:] == (component, failure):
                if entry[0] == recovery:
                    return
                break
        self._pending.append((recovery, component, failure))

    async def _deliver(
        self, recovery: bool, component: Component, failure: Failure
    ) -> None:
        if component == Component.REDIS and failure == Failure.UNAVAILABLE:
            if recovery != self._redis_down:
                return
            text = "✅ Redis снова доступен." if recovery else "⚠️ Redis недоступен."
            await self._send(self._owner_id, text)
            self._redis_down = not recovery
            return
        key = (component, failure)
        if recovery and key not in self._faults:
            return
        if recovery:
            try:
                await self._store.clear(component, failure)
            except RedisUnavailable:
                return
            self._faults.discard(key)
            text = f"✅ {component.value}: восстановлено ({_REASONS[failure]})."
        else:
            try:
                claimed = await self._store.claim(component, failure)
            except RedisUnavailable:
                claimed = key not in self._faults
            self._faults.add(key)
            if not claimed:
                return
            text = f"⚠️ {component.value}: {_REASONS[failure]}."
        try:
            await self._send(self._owner_id, text)
        except Exception:
            if not recovery:
                await self._store.clear(component, failure)
            raise
