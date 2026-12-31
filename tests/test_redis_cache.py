"""Redis failure handling and metadata cache policy."""

import asyncio
import shutil
import subprocess
import time
from pathlib import Path
from unittest.mock import AsyncMock

import fakeredis.aioredis
import pytest
from pydantic import SecretStr
from redis.asyncio import Redis
from redis.exceptions import ConnectionError as RedisConnectionError

from app import redis_client
from app.config.settings import Redis as RedisSettings
from app.metadata_cache import MetadataCache, MetadataKind
from app.redis_client import RedisClient, RedisUnavailable, RedisWriteRejected


@pytest.mark.asyncio
async def test_cache_ttl_and_memory_thresholds(monkeypatch: pytest.MonkeyPatch) -> None:
    client = fakeredis.aioredis.FakeRedis()
    redis = RedisClient(client)
    monkeypatch.setattr(
        redis, "memory", AsyncMock(return_value={"used_memory": 79, "maxmemory": 100})
    )
    cache = MetadataCache(redis)
    try:
        assert await cache.put(MetadataKind.SEARCH, "id", b"data", status=200)
        key = "tmdb:search:id"
        assert await client.ttl(key) == 3600
        await client.expire(key, 19)
        assert await cache.get(MetadataKind.SEARCH, "id") == b"data"
        assert 0 < await client.ttl(key) <= 19
        monkeypatch.setattr(
            redis,
            "memory",
            AsyncMock(return_value={"used_memory": 80, "maxmemory": 100}),
        )
        assert (await cache.memory_status()).alert
        monkeypatch.setattr(
            redis,
            "memory",
            AsyncMock(return_value={"used_memory": 90, "maxmemory": 100}),
        )
        assert not await cache.put(MetadataKind.MOVIE, "new", b"data", status=200)
        with pytest.raises(ValueError):
            await cache.put(MetadataKind.SEARCH, "error", b"data", status=500)
        await client.expire(key, 0)
        assert await cache.get(MetadataKind.SEARCH, "id") is None
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_real_redis_rejection_disconnect_and_recovery(tmp_path: Path) -> None:
    socket = tmp_path / "redis.sock"
    executable = shutil.which("redis-server")
    if executable is None:
        pytest.skip("redis-server is not installed")

    def start() -> subprocess.Popen[bytes]:
        process = subprocess.Popen(  # noqa: S603
            [
                executable,
                "--port",
                "0",
                "--unixsocket",
                str(socket),
                "--save",
                "",
                "--appendonly",
                "no",
                "--maxmemory",
                "16mb",
                "--maxmemory-policy",
                "noeviction",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        deadline = time.monotonic() + 5
        while not socket.exists() and time.monotonic() < deadline:
            if process.poll() is not None:
                raise RuntimeError("Redis failed to start")
            time.sleep(0.01)
        if not socket.exists():
            process.terminate()
            process.wait(timeout=5)
            raise TimeoutError("Redis did not start")
        return process

    process = await asyncio.to_thread(start)
    client = Redis(unix_socket_path=str(socket), socket_timeout=1)
    redis = RedisClient(client)
    try:
        assert await redis.ping()
        await redis.write("key", b"value", 60)
        assert await redis.read("key") == b"value"
        cache = MetadataCache(redis)
        assert await cache.put(MetadataKind.MOVIE, "real", b"metadata", status=200)
        await client.expire("tmdb:movie:real", 30)
        assert await cache.get(MetadataKind.MOVIE, "real") == b"metadata"
        assert 0 < await client.ttl("tmdb:movie:real") <= 30
        used = int((await client.info("memory"))["used_memory"])
        await client.config_set("maxmemory", used * 100 // 85)
        assert (await cache.memory_status()).alert
        await client.config_set("maxmemory", 1)
        assert (await cache.memory_status()).suspend_writes
        with pytest.raises(RedisWriteRejected):
            await redis.write("new", b"value", 60)
        process.terminate()
        await asyncio.to_thread(process.wait, timeout=5)
        await client.connection_pool.disconnect()
        with pytest.raises(RedisUnavailable):
            await redis.ping()
        socket.unlink(missing_ok=True)
        process = await asyncio.to_thread(start)
        assert await redis.ping()
    finally:
        await client.aclose()
        process.terminate()
        await asyncio.to_thread(process.wait, timeout=5)


@pytest.mark.asyncio
async def test_open_redis_closes_after_failed_start(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = fakeredis.aioredis.FakeRedis()
    close = AsyncMock(wraps=client.aclose)
    monkeypatch.setattr(client, "aclose", close)
    monkeypatch.setattr(client, "ping", AsyncMock(side_effect=RedisConnectionError()))
    monkeypatch.setattr(redis_client, "Redis", lambda **kwargs: client)
    with pytest.raises(RedisUnavailable):
        async with redis_client.open_redis(
            RedisSettings(password=SecretStr("placeholder"))
        ):
            pytest.fail("unavailable Redis must fail startup")
    close.assert_awaited_once()
