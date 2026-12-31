"""Redis-backed access alert aggregation and outage behavior."""

import asyncio
import shutil
import subprocess
import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest
from redis.asyncio import Redis
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import OutOfMemoryError

from app.access_alerts import (
    _RECORD,
    AccessAlerts,
    AccessAttempt,
    AlertKind,
    Interaction,
)


@pytest.fixture
def redis_socket(tmp_path: Path) -> Iterator[Path]:
    executable = shutil.which("redis-server")
    if executable is None:
        pytest.skip("redis-server is not installed")
    socket = tmp_path / "alerts.sock"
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
    try:
        deadline = time.monotonic() + 5
        while not socket.exists() and time.monotonic() < deadline:
            if process.poll() is not None:
                raise RuntimeError("Redis failed to start")
            time.sleep(0.01)
        if not socket.exists():
            raise TimeoutError("Redis did not start")
        yield socket
    finally:
        process.terminate()
        process.wait(timeout=5)


@pytest.mark.asyncio
async def test_burst_repeat_and_overflow_are_disjoint(redis_socket: Path) -> None:
    client = Redis(unix_socket_path=str(redis_socket))
    send = AsyncMock()
    admin = AsyncMock()
    now = [datetime(2026, 1, 1, tzinfo=UTC)]
    service = AccessAlerts(client, admin, send, clock=lambda: now[0])
    try:
        first = AccessAttempt(
            1, Interaction.MESSAGE, username="user", first_name="Name"
        )
        await service.record(first)
        await service.record(first)
        await asyncio.gather(
            *(
                service.record(AccessAttempt(user_id, Interaction.COMMAND))
                for user_id in range(2, 501)
            )
        )
        await service.record(first)
        assert send.await_count == 10
        assert all(
            call.args[0].kind is AlertKind.FIRST for call in send.await_args_list
        )
        assert send.await_args_list[0].args[0].username == "user"
        assert not hasattr(send.await_args_list[0].args[0], "message")
        now[0] += timedelta(minutes=5)
        await service.flush_due()
        overflow = send.await_args_list[-1].args[0]
        assert overflow.kind is AlertKind.OVERFLOW
        assert overflow.count == 491
        assert overflow.unique_users == 491
        now[0] += timedelta(minutes=55)
        await service.flush_due()
        repeat = send.await_args_list[-1].args[0]
        assert repeat.kind is AlertKind.REPEATS
        assert repeat.user_id == 1 and repeat.count == 1
        assert send.await_count == 12
        await service.flush_due()
        assert send.await_count == 12
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_outage_events_are_dropped_and_recovery_reported(
    redis_socket: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = Redis(unix_socket_path=str(redis_socket))
    send = AsyncMock()
    admin = AsyncMock()
    service = AccessAlerts(client, admin, send)
    original = client.zrangebyscore
    try:
        monkeypatch.setattr(
            client, "zrangebyscore", AsyncMock(side_effect=RedisConnectionError())
        )
        await service.record(AccessAttempt(999, Interaction.MESSAGE))
        await service.record(AccessAttempt(1000, Interaction.MESSAGE))
        assert send.await_count == 0
        admin.failure.assert_awaited_once()
        monkeypatch.setattr(client, "zrangebyscore", original)
        await service.record(AccessAttempt(1001, Interaction.CALLBACK))
        admin.recovered.assert_awaited_once()
        assert [call.args[0].user_id for call in send.await_args_list] == [1001]
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_failed_summary_send_preserves_pending_count(redis_socket: Path) -> None:
    client = Redis(unix_socket_path=str(redis_socket))
    send = AsyncMock()
    now = [datetime(2026, 1, 1, tzinfo=UTC)]
    service = AccessAlerts(client, AsyncMock(), send, clock=lambda: now[0])
    try:
        await service.record(AccessAttempt(1, Interaction.MESSAGE))
        await service.record(AccessAttempt(1, Interaction.MESSAGE))
        now[0] += timedelta(hours=1)
        send.side_effect = RuntimeError("send failed")
        with pytest.raises(RuntimeError, match="send failed"):
            await service.flush_due()
        send.side_effect = None
        await service.flush_due()
        assert send.await_args is not None
        assert send.await_args.args[0].kind is AlertKind.REPEATS
        assert send.await_args.args[0].count == 1
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_quota_uses_a_rolling_minute(redis_socket: Path) -> None:
    client = Redis(unix_socket_path=str(redis_socket))
    send = AsyncMock()
    now = [datetime(2026, 1, 1, tzinfo=UTC)]
    service = AccessAlerts(client, AsyncMock(), send, clock=lambda: now[0])
    try:
        for user_id in range(1, 11):
            await service.record(AccessAttempt(user_id, Interaction.MESSAGE))
        now[0] += timedelta(seconds=59)
        await service.record(AccessAttempt(11, Interaction.MESSAGE))
        assert send.await_count == 10
        now[0] += timedelta(seconds=1)
        await service.record(AccessAttempt(12, Interaction.MESSAGE))
        assert send.await_count == 11
        assert send.await_args is not None
        assert send.await_args.args[0].user_id == 12
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_redis_write_rejection_does_not_replay_attempt(
    redis_socket: Path,
) -> None:
    client = Redis(unix_socket_path=str(redis_socket))
    send = AsyncMock()
    admin = AsyncMock()
    service = AccessAlerts(client, admin, send)
    try:
        await client.config_set("maxmemory", 1)
        with pytest.raises(OutOfMemoryError):
            await client.set("probe", "value")
        await service.record(AccessAttempt(333, Interaction.MESSAGE))
        assert send.await_count == 0
        admin.failure.assert_awaited_once()
        await client.config_set("maxmemory", "16mb")
        await service.record(AccessAttempt(444, Interaction.MESSAGE))
        admin.recovered.assert_awaited_once()
        assert [call.args[0].user_id for call in send.await_args_list] == [444]
    finally:
        await client.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["first", "repeat", "overflow"])
async def test_lost_redis_reply_is_reconciled_without_replaying(
    redis_socket: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    client = Redis(unix_socket_path=str(redis_socket))
    send = AsyncMock()
    now = [datetime(2026, 1, 1, tzinfo=UTC)]
    service = AccessAlerts(client, AsyncMock(), send, clock=lambda: now[0])
    try:
        if kind in {"repeat", "overflow"}:
            await service.record(AccessAttempt(1, Interaction.MESSAGE))
        if kind == "overflow":
            for user_id in range(2, 11):
                await service.record(AccessAttempt(user_id, Interaction.MESSAGE))
        original_eval = client.eval

        async def lose_reply(*args: Any, **kwargs: Any) -> object:
            result = await original_eval(*args, **kwargs)
            if args[0] == _RECORD:
                raise RedisConnectionError("response lost")
            return result

        monkeypatch.setattr(client, "eval", lose_reply)
        user = 11 if kind == "overflow" else 1
        await service.record(AccessAttempt(user, Interaction.MESSAGE))
        monkeypatch.setattr(client, "eval", original_eval)
        await service.record(AccessAttempt(user, Interaction.COMMAND))
        now[0] += timedelta(hours=1)
        await service.flush_due()
        alerts = [call.args[0] for call in send.await_args_list]
        if kind == "first":
            assert [a.user_id for a in alerts] == [1]
            assert alerts[0].interaction is Interaction.COMMAND
        elif kind == "repeat":
            assert alerts[-1].kind is AlertKind.REPEATS
            assert alerts[-1].count == 1
            assert alerts[-1].interaction is Interaction.COMMAND
        else:
            assert alerts[-1].kind is AlertKind.OVERFLOW
            assert alerts[-1].count == 1 and alerts[-1].unique_users == 1
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_restart_reconciles_unfinished_record(
    redis_socket: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = Redis(unix_socket_path=str(redis_socket))
    send = AsyncMock()
    now = [datetime(2026, 1, 1, tzinfo=UTC)]
    service = AccessAlerts(client, AsyncMock(), send, clock=lambda: now[0])
    original_eval = client.eval

    async def lose_reply(*args: Any, **kwargs: Any) -> object:
        result = await original_eval(*args, **kwargs)
        if args[0] == _RECORD:
            raise RedisConnectionError("response lost")
        return result

    try:
        await service.record(AccessAttempt(1, Interaction.MESSAGE))
        monkeypatch.setattr(client, "eval", lose_reply)
        await service.record(AccessAttempt(1, Interaction.MESSAGE))
        monkeypatch.setattr(client, "eval", original_eval)
        restarted = AccessAlerts(client, AsyncMock(), send, clock=lambda: now[0])
        await restarted.record(AccessAttempt(1, Interaction.CALLBACK))
        now[0] += timedelta(hours=1)
        await restarted.flush_due()
        assert send.await_args is not None
        assert send.await_args.args[0].kind is AlertKind.REPEATS
        assert send.await_args.args[0].count == 1
        assert send.await_args.args[0].interaction is Interaction.CALLBACK
    finally:
        await client.aclose()
