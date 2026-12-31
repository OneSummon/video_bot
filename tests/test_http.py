"""HTTP session lifecycle and bounded retries."""

import asyncio
import time
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiohttp import ClientConnectionError, ClientSession, ClientTimeout, web
from aiohttp.test_utils import TestServer
from pydantic import SecretStr
from yarl import URL

from app import http_sessions
from app.config.settings import Integrations
from app.http_retry import request_safe
from app.http_sessions import open_http_sessions


def fake_session() -> MagicMock:
    session = MagicMock()
    session.timeout = ClientTimeout(total=10, connect=5)
    return session


@pytest.mark.asyncio
async def test_sessions_are_isolated_and_closed() -> None:
    settings = Integrations(
        tmdb_api_key=SecretStr("key"),
        prowlarr_api_key=SecretStr("key2"),
        qbittorrent_username="user",
        qbittorrent_password=SecretStr("password"),
    )
    async with open_http_sessions(settings) as sessions:
        assert sessions.tmdb.timeout.connect == 5
        assert sessions.prowlarr.timeout.total == 30
        assert sessions.qbittorrent.timeout.total == 5
        assert sessions.prowlarr.headers["X-Api-Key"] == "key2"
        sessions.qbittorrent.cookie_jar.update_cookies(
            {"session": "secret"}, URL("http://qbittorrent/")
        )
        assert len(sessions.qbittorrent.cookie_jar) == 1
        assert len(sessions.tmdb.cookie_jar) == 0
        assert len(sessions.prowlarr.cookie_jar) == 0
    assert (
        sessions.tmdb.closed
        and sessions.prowlarr.closed
        and sessions.qbittorrent.closed
    )


@pytest.mark.asyncio
async def test_partial_session_startup_is_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    created: list[ClientSession] = []

    def factory(**kwargs: Any) -> ClientSession:
        if created:
            raise RuntimeError("session creation failed")
        session = ClientSession(**kwargs)
        created.append(session)
        return session

    monkeypatch.setattr(http_sessions, "ClientSession", factory)
    settings = Integrations(
        tmdb_api_key=SecretStr("key"),
        prowlarr_api_key=SecretStr("key2"),
        qbittorrent_username="user",
        qbittorrent_password=SecretStr("password"),
    )
    with pytest.raises(RuntimeError, match="session creation failed"):
        async with open_http_sessions(settings):
            pytest.fail("startup should fail")
    assert created[0].closed


@pytest.mark.asyncio
async def test_sessions_reuse_connections_and_send_prowlarr_key() -> None:
    peers: list[object] = []
    headers: list[str | None] = []

    async def endpoint(request: web.Request) -> web.Response:
        assert request.transport is not None
        peers.append(request.transport.get_extra_info("peername"))
        headers.append(request.headers.get("X-Api-Key"))
        return web.json_response({"ok": True})

    app = web.Application()
    app.router.add_get("/check", endpoint)
    async with TestServer(app) as server:
        base = str(server.make_url("/"))
        settings = Integrations(
            tmdb_api_key=SecretStr("key"),
            prowlarr_api_key=SecretStr("key2"),
            qbittorrent_username="user",
            qbittorrent_password=SecretStr("password"),
            tmdb_url=base,
            prowlarr_url=base,
            qbittorrent_url=base,
        )
        async with open_http_sessions(settings) as sessions:
            for _ in range(2):
                async with sessions.prowlarr.get("check") as response:
                    assert await response.json() == {"ok": True}
            async with sessions.tmdb.get("check") as response:
                assert response.status == 200
    assert peers[0] == peers[1]
    assert headers == ["key2", "key2", None]


@pytest.mark.asyncio
async def test_response_body_respects_remaining_budget() -> None:
    release = asyncio.Event()

    async def endpoint(request: web.Request) -> web.StreamResponse:
        response = web.StreamResponse()
        await response.prepare(request)
        await release.wait()
        return response

    app = web.Application()
    app.router.add_get("/slow", endpoint)
    async with TestServer(app) as server:
        try:
            async with ClientSession(
                timeout=ClientTimeout(total=10, connect=2)
            ) as session:
                response = await request_safe(
                    session,
                    "GET",
                    str(server.make_url("/slow")),
                    deadline=time.monotonic() + 0.2,
                )
                with pytest.raises(TimeoutError):
                    await response.read()
        finally:
            release.set()


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [400, 403, 404])
async def test_permanent_http_errors_are_not_retried(status: int) -> None:
    response = MagicMock(status=status)
    session = fake_session()
    session.request = AsyncMock(return_value=response)
    assert (
        await request_safe(session, "GET", "/x", deadline=100, clock=lambda: 0)
        is response
    )
    assert session.request.await_count == 1


@pytest.mark.asyncio
async def test_retry_after_and_authentication_renewal() -> None:
    first = MagicMock(status=401)
    second = MagicMock(status=429, headers={"Retry-After": "4"})
    third = MagicMock(status=200)
    session = fake_session()
    session.request = AsyncMock(side_effect=[first, second, third])
    renew = AsyncMock()
    sleep = AsyncMock()
    result = await request_safe(
        session,
        "GET",
        "/x",
        deadline=100,
        clock=lambda: 0,
        renew=renew,
        sleep=sleep,
        jitter=lambda: 0,
    )
    assert result is third
    renew.assert_awaited_once()
    sleep.assert_awaited_once_with(4)
    first.release.assert_called_once()
    second.release.assert_called_once()


@pytest.mark.asyncio
async def test_retry_budget_and_mutation_guard() -> None:
    session = fake_session()
    session.request = AsyncMock(side_effect=ClientConnectionError())
    with pytest.raises(TimeoutError):
        await request_safe(
            session,
            "GET",
            "/x",
            deadline=1,
            clock=lambda: 0,
            sleep=AsyncMock(),
            jitter=lambda: 0,
        )
    assert session.request.await_count == 1
    with pytest.raises(ValueError):
        await request_safe(session, "POST", "/x", deadline=100)


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [500, 502, 503, 504])
async def test_server_errors_retry_with_backoff(status: int) -> None:
    first = MagicMock(status=status)
    second = MagicMock(status=status)
    third = MagicMock(status=200)
    session = fake_session()
    session.request = AsyncMock(side_effect=[first, second, third])
    sleep = AsyncMock()
    assert (
        await request_safe(
            session,
            "GET",
            "/x",
            deadline=100,
            clock=lambda: 0,
            sleep=sleep,
            jitter=lambda: 0.25,
        )
        is third
    )
    assert [call.args[0] for call in sleep.await_args_list] == [1.25, 2.25]
    request_timeout = session.request.await_args_list[0].kwargs["timeout"]
    assert request_timeout.total == 10
    assert request_timeout.connect == 5
    first.release.assert_called_once()
    second.release.assert_called_once()


@pytest.mark.asyncio
async def test_retry_after_date_and_timeout_exhaustion() -> None:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    first = MagicMock(
        status=429,
        headers={
            "Retry-After": format_datetime(now + timedelta(seconds=10), usegmt=True)
        },
    )
    second = MagicMock(status=200)
    session = fake_session()
    session.request = AsyncMock(side_effect=[first, second])
    sleep = AsyncMock()
    assert (
        await request_safe(
            session,
            "GET",
            "/x",
            deadline=100,
            clock=lambda: 0,
            wall_clock=lambda: now,
            sleep=sleep,
            jitter=lambda: 0,
        )
        is second
    )
    sleep.assert_awaited_once_with(10)
    session.request = AsyncMock(side_effect=TimeoutError())
    with pytest.raises(TimeoutError):
        await request_safe(
            session,
            "GET",
            "/x",
            deadline=100,
            clock=lambda: 0,
            sleep=AsyncMock(),
            jitter=lambda: 0,
        )
    assert session.request.await_count == 3


@pytest.mark.asyncio
async def test_no_retry_for_unauthorized_without_renewal() -> None:
    response = MagicMock(status=401)
    session = fake_session()
    session.request = AsyncMock(return_value=response)
    assert (
        await request_safe(session, "GET", "/x", deadline=100, clock=lambda: 0)
        is response
    )
    assert session.request.await_count == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("header", [None, "invalid-date", "Wed, 01 Jan 2020 00:00:00"])
async def test_invalid_retry_after_uses_backoff(header: str | None) -> None:
    response = MagicMock(status=429, headers={"Retry-After": header})
    success = MagicMock(status=200)
    session = fake_session()
    session.request = AsyncMock(side_effect=[response, success])
    sleep = AsyncMock()
    assert (
        await request_safe(
            session,
            "GET",
            "/x",
            deadline=100,
            clock=lambda: 0,
            sleep=sleep,
            jitter=lambda: 0,
        )
        is success
    )
    sleep.assert_awaited_once_with(1)


@pytest.mark.asyncio
async def test_expired_budget_and_retry_limit_fail_before_request() -> None:
    session = fake_session()
    session.request = AsyncMock()
    with pytest.raises(TimeoutError):
        await request_safe(session, "GET", "/x", deadline=0, clock=lambda: 0)
    with pytest.raises(ValueError):
        await request_safe(session, "GET", "/x", deadline=100, extra_attempts=3)
    session.request.assert_not_awaited()


@pytest.mark.asyncio
async def test_auth_failure_on_last_attempt_does_not_renew() -> None:
    response = MagicMock(status=401)
    session = fake_session()
    session.request = AsyncMock(return_value=response)
    renew = AsyncMock()
    assert (
        await request_safe(
            session,
            "GET",
            "/x",
            deadline=100,
            clock=lambda: 0,
            extra_attempts=0,
            renew=renew,
        )
        is response
    )
    renew.assert_not_awaited()


@pytest.mark.asyncio
async def test_cancellation_propagates() -> None:
    session = fake_session()
    session.request = AsyncMock(side_effect=asyncio.CancelledError)
    with pytest.raises(asyncio.CancelledError):
        await request_safe(session, "GET", "/x", deadline=100, clock=lambda: 0)
