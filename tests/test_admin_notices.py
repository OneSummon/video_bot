"""Administrative alerts suppress repeats and defer Telegram outages."""

from unittest.mock import AsyncMock

import fakeredis.aioredis
import pytest

from app.admin_notices import AdminNotices, Component, Failure, Lifecycle, NoticeStore


@pytest.mark.asyncio
async def test_suppression_recovery_and_redaction() -> None:
    redis = fakeredis.aioredis.FakeRedis()
    send = AsyncMock()
    service = AdminNotices(123, send, NoticeStore(redis))
    try:
        await service.failure(Component.TMDB, Failure.UNAVAILABLE)
        assert await redis.ttl("alerts:technical:tmdb:unavailable") == 1800
        await service.failure(Component.TMDB, Failure.UNAVAILABLE)
        await service.failure(Component.PROWLARR, Failure.UNAVAILABLE)
        assert send.await_count == 2
        await service.recovered(Component.TMDB, Failure.UNAVAILABLE)
        await service.failure(Component.TMDB, Failure.UNAVAILABLE)
        assert send.await_count == 4
        assert all(call.args[0] == 123 for call in send.await_args_list)
        assert all("secret" not in call.args[1] for call in send.await_args_list)
        with pytest.raises(ValueError):
            await service.failure("secret-query", Failure.UNAVAILABLE)  # type: ignore[arg-type]
    finally:
        await redis.aclose()


@pytest.mark.asyncio
async def test_telegram_outage_is_deferred_and_redis_outage_bypasses_redis() -> None:
    redis = fakeredis.aioredis.FakeRedis()
    send = AsyncMock()
    service = AdminNotices(123, send, NoticeStore(redis))
    try:
        await service.telegram_disconnected()
        await service.failure(Component.TMDB, Failure.UNAVAILABLE)
        await service.failure(Component.TMDB, Failure.UNAVAILABLE)
        await service.lifecycle(Lifecycle.STARTUP)
        assert send.await_count == 0
        await service.telegram_reconnected()
        assert send.await_count == 4
        assert "telegram" in send.await_args_list[0].args[1]
        assert "telegram" in send.await_args_list[3].args[1]
        await redis.aclose()
        await service.failure(Component.REDIS, Failure.UNAVAILABLE)
        await service.failure(Component.REDIS, Failure.UNAVAILABLE)
        await service.recovered(Component.REDIS, Failure.UNAVAILABLE)
        assert send.await_count == 6
    finally:
        await redis.aclose()


@pytest.mark.asyncio
async def test_redis_recovery_only_after_outage() -> None:
    async with fakeredis.aioredis.FakeRedis() as redis:
        send = AsyncMock()
        service = AdminNotices(123, send, NoticeStore(redis))
        for _ in range(3):
            await service.recovered(Component.REDIS, Failure.UNAVAILABLE)
        send.assert_not_awaited()

        for cycle in (1, 2):
            for _ in range(2):
                await service.failure(Component.REDIS, Failure.UNAVAILABLE)
            assert send.await_count == 2 * cycle - 1
            for _ in range(3):
                await service.recovered(Component.REDIS, Failure.UNAVAILABLE)
            assert send.await_count == 2 * cycle
