"""Identity checks and temporary owner test access."""

import asyncio
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from enum import StrEnum

from app.config.settings import Telegram


class Role(StrEnum):
    PRIMARY = "primary"
    OWNER = "owner"
    OUTSIDER = "outsider"


@dataclass(frozen=True)
class Identity:
    primary_user_id: int
    owner_user_id: int

    def role(self, user_id: int) -> Role:
        if user_id == self.primary_user_id:
            return Role.PRIMARY
        if user_id == self.owner_user_id:
            return Role.OWNER
        return Role.OUTSIDER


@dataclass(frozen=True)
class TestAccessStatus:
    enabled: bool
    remaining_seconds: float


class AccessController:
    """Own ephemeral test access; caller supplies queued-owner cancellation."""

    def __init__(
        self,
        settings: Telegram,
        cancel_owner_queued: Callable[[], Awaitable[None]],
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._identity = Identity(settings.primary_user_id, settings.owner_user_id)
        self._minimum = settings.test_min_minutes
        self._default = settings.test_default_minutes
        self._maximum = settings.test_max_minutes
        self._cancel_owner_queued = cancel_owner_queued
        self._clock = clock
        self._expires_at: float | None = None
        self._cleanup_pending = False
        self._lock = asyncio.Lock()
        self._changed = asyncio.Event()

    @property
    def identity(self) -> Identity:
        return self._identity

    @property
    def owner_enabled(self) -> bool:
        """Check eligibility without awaiting queue cleanup under the queue lock."""
        return self._expires_at is not None and self._clock() < self._expires_at

    def is_owner(self, user_id: int) -> bool:
        return self.identity.role(user_id) is Role.OWNER

    def _require_owner(self, user_id: int) -> None:
        if not self.is_owner(user_id):
            raise PermissionError("owner access required")

    async def _expire_and_cleanup(self) -> None:
        if self._expires_at is not None and self._clock() >= self._expires_at:
            self._expires_at = None
            self._cleanup_pending = True
        if self._cleanup_pending:
            await self._cancel_owner_queued()
            self._cleanup_pending = False

    async def activate(
        self, user_id: int, minutes: str | None = None
    ) -> TestAccessStatus:
        self._require_owner(user_id)
        if minutes is None:
            duration = self._default
        elif re.fullmatch(r"[0-9]+", minutes):
            duration = int(minutes)
        else:
            raise ValueError("duration must be whole minutes")
        if not self._minimum <= duration <= self._maximum:
            raise ValueError("duration outside allowed range")
        async with self._lock:
            await self._expire_and_cleanup()
            self._expires_at = self._clock() + duration * 60
            self._changed.set()
            return TestAccessStatus(True, duration * 60)

    async def deactivate(self, user_id: int) -> None:
        self._require_owner(user_id)
        async with self._lock:
            if self._expires_at is not None:
                self._expires_at = None
                self._cleanup_pending = True
                self._changed.set()
            await self._expire_and_cleanup()

    async def status(self, user_id: int) -> TestAccessStatus:
        self._require_owner(user_id)
        async with self._lock:
            await self._expire_and_cleanup()
            if self._expires_at is None:
                return TestAccessStatus(False, 0)
            return TestAccessStatus(True, max(0, self._expires_at - self._clock()))

    async def may_use(self, user_id: int) -> bool:
        role = self.identity.role(user_id)
        if role is Role.PRIMARY:
            return True
        if role is Role.OUTSIDER:
            return False
        return (await self.status(user_id)).enabled

    async def monitor_expiry(self) -> None:
        """Monitor expiry as an owned background task."""
        while True:
            async with self._lock:
                await self._expire_and_cleanup()
                remaining = (
                    None
                    if self._expires_at is None
                    else max(0, self._expires_at - self._clock())
                )
                self._changed.clear()
            if remaining is None:
                await self._changed.wait()
            else:
                try:
                    await asyncio.wait_for(self._changed.wait(), timeout=remaining)
                except TimeoutError:
                    continue
