"""Redis lifetime and explicit failure boundaries."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from redis.asyncio import Redis
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import ResponseError
from redis.exceptions import TimeoutError as RedisTimeoutError

from app.config.settings import Redis as RedisSettings


class RedisUnavailable(RuntimeError):
    """Redis cannot be reached."""


class RedisWriteRejected(RuntimeError):
    """Redis explicitly rejected a write."""


class RedisClient:
    def __init__(self, client: Redis) -> None:
        self.client = client

    async def ping(self) -> bool:
        try:
            return bool(await self.client.ping())
        except (RedisConnectionError, RedisTimeoutError) as error:
            raise RedisUnavailable("Redis unavailable") from error

    async def read(self, key: str) -> bytes | None:
        try:
            result = await self.client.get(key)
            if isinstance(result, str):
                raise TypeError("Redis must return bytes")
            return result
        except (RedisConnectionError, RedisTimeoutError) as error:
            raise RedisUnavailable("Redis unavailable") from error

    async def write(self, key: str, value: bytes, ttl: int) -> None:
        try:
            await self.client.set(key, value, ex=ttl)
        except (RedisConnectionError, RedisTimeoutError) as error:
            raise RedisUnavailable("Redis unavailable") from error
        except ResponseError as error:
            raise RedisWriteRejected("Redis rejected a write") from error

    async def memory(self) -> dict[str, Any]:
        try:
            result: dict[str, Any] = await self.client.info("memory")
            return result
        except (RedisConnectionError, RedisTimeoutError) as error:
            raise RedisUnavailable("Redis unavailable") from error


@asynccontextmanager
async def open_redis(
    settings: RedisSettings, *, probe: bool = True
) -> AsyncIterator[RedisClient]:
    client = Redis(
        host=settings.host,
        port=settings.port,
        password=settings.password.get_secret_value(),
        socket_connect_timeout=3,
        socket_timeout=5,
    )
    try:
        adapter = RedisClient(client)
        if probe:
            await adapter.ping()
        yield adapter
    finally:
        await client.aclose()
