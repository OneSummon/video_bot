"""Bounded retry policy for safe HTTP requests."""

import asyncio
import random
import time
from collections.abc import Awaitable, Callable, Mapping
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime

from aiohttp import ClientConnectionError, ClientResponse, ClientSession, ClientTimeout

Clock = Callable[[], float]
Sleep = Callable[[float], Awaitable[None]]
Renew = Callable[[], Awaitable[None]]


def _retry_after(value: str | None, now: datetime) -> float:
    if not value:
        return 0
    try:
        return max(0.0, float(value))
    except ValueError:
        try:
            target = parsedate_to_datetime(value)
            if target.utcoffset() is None:
                return 0
            return max(0.0, (target - now).total_seconds())
        except ValueError, TypeError, OverflowError:
            return 0


async def request_safe(
    session: ClientSession,
    method: str,
    url: str,
    *,
    deadline: float,
    params: Mapping[str, str] | None = None,
    renew: Renew | None = None,
    clock: Clock = time.monotonic,
    sleep: Sleep = asyncio.sleep,
    jitter: Callable[[], float] = lambda: random.uniform(0, 0.5),  # noqa: S311
    wall_clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    extra_attempts: int = 2,
) -> ClientResponse:
    """Retry safe requests only within an absolute monotonic deadline."""
    if method.upper() not in {"GET", "HEAD", "OPTIONS"}:
        raise ValueError("only safe HTTP methods may be retried")
    if not 0 <= extra_attempts <= 2:
        raise ValueError("invalid retry count")
    renewed = False
    for attempt in range(extra_attempts + 1):
        remaining = deadline - clock()
        if remaining <= 0:
            raise TimeoutError("HTTP request budget exhausted")
        base_timeout = session.timeout
        total = min(remaining, base_timeout.total or remaining)
        timeout = ClientTimeout(
            total=total,
            connect=base_timeout.connect,
            sock_connect=base_timeout.sock_connect,
            sock_read=base_timeout.sock_read,
            ceil_threshold=float("inf"),
        )
        try:
            async with asyncio.timeout(remaining):
                response = await session.request(
                    method, url, params=params, timeout=timeout
                )
        except ClientConnectionError, TimeoutError:
            if attempt == extra_attempts:
                raise
            delay = 2**attempt + jitter()
        else:
            if response.status == 401 and renew is not None and not renewed:
                if attempt == extra_attempts:
                    return response
                response.release()
                renewed = True
                remaining = deadline - clock()
                if remaining <= 0:
                    raise TimeoutError("HTTP request budget exhausted")
                async with asyncio.timeout(remaining):
                    await renew()
                continue
            if (
                response.status not in {429, 500, 502, 503, 504}
                or attempt == extra_attempts
            ):
                return response
            delay = max(
                2**attempt + jitter(),
                _retry_after(response.headers.get("Retry-After"), wall_clock())
                if response.status == 429
                else 0,
            )
            response.release()
        remaining = deadline - clock()
        if delay >= remaining:
            raise TimeoutError("HTTP request budget exhausted")
        await sleep(delay)
    raise AssertionError("unreachable")
