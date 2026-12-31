"""Redis-backed unauthorized access alerts and disjoint summaries."""

import asyncio
import json
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any
from uuid import uuid4

import structlog
from redis.asyncio import Redis
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import ResponseError
from redis.exceptions import TimeoutError as RedisTimeoutError

from app.admin_notices import AdminNotices, Component, Failure


class Interaction(StrEnum):
    COMMAND = "command"
    MESSAGE = "message"
    CALLBACK = "callback"
    OTHER = "other"


class AlertKind(StrEnum):
    FIRST = "first"
    REPEATS = "repeats"
    OVERFLOW = "overflow"


@dataclass(frozen=True)
class AccessAttempt:
    user_id: int
    interaction: Interaction
    username: str | None = None
    first_name: str | None = None
    last_name: str | None = None


@dataclass(frozen=True)
class AccessAlert:
    kind: AlertKind
    timestamp: datetime
    user_id: int | None = None
    interaction: Interaction | None = None
    username: str | None = None
    first_name: str | None = None
    last_name: str | None = None
    count: int = 1
    unique_users: int | None = None
    period_start: datetime | None = None


_RECORD = """
local now = tonumber(ARGV[1])
local uid = ARGV[2]
local payload = ARGV[3]
redis.call('SET', KEYS[6], '1', 'PX', 1000)
redis.call('DEL', KEYS[6])
redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', now - 60000)
if redis.call('ZCARD', KEYS[1]) >= 10 then
    local old_count = redis.call('HGET', KEYS[4], 'count') or ''
    local old_start = redis.call('HGET', KEYS[4], 'start') or ''
    local old_last = redis.call('HGET', KEYS[4], 'last') or ''
    local old_member = redis.call('SISMEMBER', KEYS[5], uid)
    redis.call('HSET', KEYS[7], 'kind', 'overflow', 'uid', uid,
        'count', old_count, 'start', old_start, 'last', old_last,
        'member', old_member)
    redis.call('HSETNX', KEYS[4], 'start', now)
    redis.call('HSET', KEYS[4], 'last', now)
    redis.call('HINCRBY', KEYS[4], 'count', 1)
    redis.call('SADD', KEYS[5], uid)
    return 'overflow'
end
if redis.call('EXISTS', KEYS[2]) == 1 then
    redis.call('HSET', KEYS[7], 'kind', 'repeat', 'uid', uid,
        'count', redis.call('HGET', KEYS[2], 'count'),
        'payload', redis.call('HGET', KEYS[2], 'payload'),
        'last', redis.call('HGET', KEYS[2], 'last'))
    redis.call('HINCRBY', KEYS[2], 'count', 1)
    redis.call('HSET', KEYS[2], 'payload', payload, 'last', now)
    return 'repeat'
end
redis.call('HSET', KEYS[7], 'kind', 'first', 'uid', uid,
    'member', uid .. ':' .. now)
redis.call('HSET', KEYS[2], 'count', 0, 'payload', payload, 'last', now)
redis.call('ZADD', KEYS[3], now + 3600000, uid)
redis.call('ZADD', KEYS[1], now, uid .. ':' .. now)
return 'first'
"""

_UNDO = """
local kind = redis.call('HGET', KEYS[1], 'kind')
if not kind then return 0 end
local uid = redis.call('HGET', KEYS[1], 'uid')
local userkey = ARGV[1] .. uid
if kind == 'first' then
    redis.call('DEL', userkey)
    redis.call('ZREM', KEYS[3], uid)
    redis.call('ZREM', KEYS[2], redis.call('HGET', KEYS[1], 'member'))
elseif kind == 'repeat' then
    redis.call('HSET', userkey,
        'count', redis.call('HGET', KEYS[1], 'count'),
        'payload', redis.call('HGET', KEYS[1], 'payload'),
        'last', redis.call('HGET', KEYS[1], 'last'))
elseif kind == 'overflow' then
    local count = redis.call('HGET', KEYS[1], 'count')
    if count == '' then
        redis.call('DEL', KEYS[4])
    else
        redis.call('HSET', KEYS[4], 'count', count,
            'start', redis.call('HGET', KEYS[1], 'start'),
            'last', redis.call('HGET', KEYS[1], 'last'))
    end
    if redis.call('HGET', KEYS[1], 'member') == '0' then
        redis.call('SREM', KEYS[5], uid)
    else
        redis.call('SADD', KEYS[5], uid)
    end
end
redis.call('DEL', KEYS[1])
return 1
"""

_PREFIX = "access:alerts:"
_QUOTA = _PREFIX + "quota"
_DUE = _PREFIX + "due"
_OVERFLOW = _PREFIX + "overflow"
_USERS = _PREFIX + "overflow_users"


def _at(milliseconds: int) -> datetime:
    return datetime.fromtimestamp(milliseconds / 1000, UTC)


class AccessAlerts:
    """Serialize alert accounting while Redis persists windows and counters."""

    def __init__(
        self,
        redis: Redis,
        admin: AdminNotices,
        send: Callable[[AccessAlert], Awaitable[None]],
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._redis = redis
        self._admin = admin
        self._send = send
        self._clock = clock
        self._monotonic = monotonic
        self._down = False
        self._last_log: float | None = None
        self._lock = asyncio.Lock()
        self._reconciled = False
        self._pending_operation: str | None = None

    async def record(self, attempt: AccessAttempt) -> None:
        if attempt.user_id <= 0:
            raise ValueError("invalid user ID")
        interaction = Interaction(attempt.interaction)
        now = self._now()
        payload = json.dumps(
            {
                "user_id": attempt.user_id,
                "interaction": interaction.value,
                "username": attempt.username,
                "first_name": attempt.first_name,
                "last_name": attempt.last_name,
            },
            ensure_ascii=False,
        )
        async with self._lock:
            try:
                await self._repair()
                await self._flush(now)
                operation = _PREFIX + "operation:" + uuid4().hex
                try:
                    result: Any = await self._redis.eval(
                        _RECORD,
                        7,
                        _QUOTA,
                        self._user_key(attempt.user_id),
                        _DUE,
                        _OVERFLOW,
                        _USERS,
                        _PREFIX + "write_probe",
                        operation,
                        now,
                        attempt.user_id,
                        payload,
                    )
                    await self._redis.delete(operation)
                except RedisConnectionError, RedisTimeoutError, ResponseError:
                    self._pending_operation = operation
                    raise
                await self._recovered()
            except RedisConnectionError, RedisTimeoutError, ResponseError:
                await self._unavailable()
                return
            if result in (b"first", "first"):
                await self._send(self._user_alert(AlertKind.FIRST, now, payload, 1))

    async def flush_due(self) -> None:
        async with self._lock:
            try:
                await self._repair()
                await self._flush(self._now())
                await self._recovered()
            except RedisConnectionError, RedisTimeoutError, ResponseError:
                await self._unavailable()

    async def _repair(self) -> None:
        if not self._reconciled:
            async for operation in self._redis.scan_iter(match=_PREFIX + "operation:*"):
                await self._undo(operation)
            self._reconciled = True
        if self._pending_operation is not None:
            await self._undo(self._pending_operation)
            self._pending_operation = None

    async def _undo(self, operation: str | bytes) -> None:
        await self._redis.eval(
            _UNDO, 5, operation, _QUOTA, _DUE, _OVERFLOW, _USERS, _PREFIX + "user:"
        )

    def _now(self) -> int:
        value = self._clock()
        if value.utcoffset() is None:
            raise ValueError("clock must be timezone-aware")
        return int(value.timestamp() * 1000)

    @staticmethod
    def _user_key(user_id: int) -> str:
        return f"{_PREFIX}user:{user_id}"

    @staticmethod
    def _user_alert(
        kind: AlertKind, timestamp: int, payload: str | bytes, count: int
    ) -> AccessAlert:
        data = json.loads(payload)
        return AccessAlert(
            kind=kind,
            timestamp=_at(timestamp),
            user_id=data["user_id"],
            interaction=Interaction(data["interaction"]),
            username=data["username"],
            first_name=data["first_name"],
            last_name=data["last_name"],
            count=count,
        )

    async def _flush(self, now: int) -> None:
        due = await self._redis.zrangebyscore(_DUE, "-inf", now)
        for raw_user in due:
            if not isinstance(raw_user, (str, bytes)):
                raise TypeError("invalid Redis due entry")
            user_id = int(raw_user)
            key = self._user_key(user_id)
            data = await self._redis.hgetall(key)
            if data and int(data[b"count"]) > 0:
                await self._send(
                    self._user_alert(
                        AlertKind.REPEATS,
                        int(data[b"last"]),
                        data[b"payload"],
                        int(data[b"count"]),
                    )
                )
            async with self._redis.pipeline(transaction=True) as pipe:
                pipe.delete(key)
                pipe.zrem(_DUE, raw_user)
                await pipe.execute()

        overflow = await self._redis.hgetall(_OVERFLOW)
        if overflow and now - int(overflow[b"start"]) >= 300000:
            unique = await self._redis.scard(_USERS)
            await self._send(
                AccessAlert(
                    kind=AlertKind.OVERFLOW,
                    timestamp=_at(int(overflow[b"last"])),
                    period_start=_at(int(overflow[b"start"])),
                    count=int(overflow[b"count"]),
                    unique_users=unique,
                )
            )
            await self._redis.delete(_OVERFLOW, _USERS)

    async def _unavailable(self) -> None:
        current = self._monotonic()
        if self._last_log is None or current - self._last_log >= 1800:
            structlog.get_logger().warning("service_unavailable", component="redis")
            self._last_log = current
        if not self._down:
            self._down = True
            await self._admin.failure(Component.REDIS, Failure.UNAVAILABLE)

    async def _recovered(self) -> None:
        if self._down:
            await self._admin.recovered(Component.REDIS, Failure.UNAVAILABLE)
            self._down = False
