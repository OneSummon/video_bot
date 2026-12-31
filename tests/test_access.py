"""Identity, test access, expiry, and queued-owner cleanup."""

import asyncio
from unittest.mock import AsyncMock

import pytest
from pydantic import SecretStr

from app.access import AccessController, Role
from app.config.settings import Telegram


@pytest.mark.asyncio
async def test_roles_test_mode_boundaries_renewal_and_restart() -> None:
    now = [1000.0]
    cancel = AsyncMock()
    settings = Telegram(
        bot_token=SecretStr("placeholder"), primary_user_id=1, owner_user_id=2
    )
    access = AccessController(settings, cancel, clock=lambda: now[0])
    assert access.identity.role(3) is Role.OUTSIDER
    assert access.is_owner(2)
    assert await access.may_use(1)
    assert not await access.may_use(2)
    assert not await access.may_use(3)
    assert (await access.activate(2)).remaining_seconds == 3600
    for bad in ("0", "-1", "1.5", "1441", "abc", ""):
        with pytest.raises(ValueError):
            await access.activate(2, bad)
        assert (await access.status(2)).remaining_seconds == 3600
    with pytest.raises(PermissionError):
        await access.activate(1)
    assert (await access.activate(2, "1")).remaining_seconds == 60
    now[0] += 30
    assert (await access.activate(2, "1440")).remaining_seconds == 86400
    now[0] += 86400
    assert not await access.may_use(2)
    cancel.assert_awaited_once()
    assert await access.may_use(1)
    assert not (
        await AccessController(settings, cancel, clock=lambda: now[0]).status(2)
    ).enabled


@pytest.mark.asyncio
async def test_expiry_monitor_and_failed_cleanup_retry() -> None:
    now = [0.0]
    cleaned = asyncio.Event()
    cancel = AsyncMock(side_effect=[RuntimeError("temporary"), None])
    settings = Telegram(
        bot_token=SecretStr("placeholder"), primary_user_id=1, owner_user_id=2
    )
    access = AccessController(settings, cancel, clock=lambda: now[0])
    await access.activate(2, "1")
    now[0] = 60
    with pytest.raises(RuntimeError):
        await access.status(2)
    assert not (await access.status(2)).enabled
    assert cancel.await_count == 2

    async def cleanup() -> None:
        cleaned.set()

    access = AccessController(settings, cleanup, clock=lambda: now[0])
    monitor = asyncio.create_task(access.monitor_expiry())
    try:
        await access.activate(2, "1")
        now[0] += 60
        access._changed.set()
        await asyncio.wait_for(cleaned.wait(), 2)
        assert not await access.may_use(2)
    finally:
        monitor.cancel()
        with pytest.raises(asyncio.CancelledError):
            await monitor


@pytest.mark.asyncio
async def test_deactivation_cancels_only_once() -> None:
    cancel = AsyncMock()
    settings = Telegram(
        bot_token=SecretStr("placeholder"), primary_user_id=1, owner_user_id=2
    )
    access = AccessController(settings, cancel)
    await access.activate(2)
    await access.deactivate(2)
    await access.deactivate(2)
    cancel.assert_awaited_once()
    assert not await access.may_use(2)
