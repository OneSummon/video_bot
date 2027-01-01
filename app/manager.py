"""One durable FIFO consumer and serialized queue controls."""

import asyncio
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.access import AccessController
from app.config.settings import Downloads
from app.job_states import JobStatus as State
from app.job_states import can_transition
from app.models import DownloadJob as Job


class Refused(ValueError):
    """Queue admission denied."""


class AttemptFailed(RuntimeError):
    """Expected acquisition failure."""


def utc() -> datetime:
    return datetime.now(UTC)


class DownloadManager:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        cfg: Downloads,
        access: AccessController,
        execute: Callable[[Job], Awaitable[None]],
        cleanup: Callable[[int], Awaitable[None]],
        notify: Callable[[], Awaitable[None]],
        clock: Callable[[], datetime] = utc,
    ) -> None:
        self.sessions = sessions
        self.cfg = cfg
        self.access = access
        self.execute = execute
        self.cleanup = cleanup
        self.notify = notify
        self.clock = clock
        self.lock = asyncio.Lock()
        self.wake = asyncio.Event()
        self.running = False
        self.stopping = asyncio.Event()
        self.task: asyncio.Future[None] | None = None
        self.current: int | None = None

    def interrupt(self, uid: int) -> None:
        if self.current == uid and self.task:
            self.task.cancel()

    async def admit(
        self,
        user: int,
        title: int,
        season: int | None = None,
        episode: int | None = None,
        *,
        selected_release: str | None = None,
    ) -> int:
        if self.stopping.is_set() or not await self.access.may_use(user):
            raise Refused("access")
        owner = self.access.is_owner(user)
        preempt = None
        async with self.lock:
            async with self.sessions.begin() as s:
                jobs = list(
                    await s.scalars(
                        select(Job).where(
                            (Job.active_slot == 1) | (Job.status == State.PENDING)
                        )
                    )
                )
                if owner and not self.access.owner_enabled:
                    raise Refused("expired")
                waiting = 0
                busy = False
                for j in jobs:
                    if (j.user_id, j.title_id, j.season_number, j.episode_number) == (
                        user,
                        title,
                        season,
                        episode,
                    ):
                        raise Refused("duplicate")
                    if j.user_id != user and not owner:
                        if j.status == State.UPLOADING:
                            raise Refused("sending")
                        if j.active_slot:
                            preempt = j.id
                            j.cleanup_pending = True
                            j.active_slot = None
                        j.status = State.CANCELLED
                    elif j.active_slot:
                        busy = True
                    else:
                        waiting += 1
                if waiting >= self.cfg.queue_capacity + int(not busy):
                    raise Refused("full")
                job = Job(
                    user_id=user,
                    title_id=title,
                    season_number=season,
                    episode_number=episode,
                    selected_release=selected_release,
                    status=State.PENDING,
                    created_at=self.clock(),
                )
                s.add(job)
                await s.flush()
                uid = job.id
            if preempt:
                self.interrupt(preempt)
            self.wake.set()
        if preempt:
            await self.notify()
        return uid

    async def waiting(self, user: int) -> list[Job]:
        async with self.sessions() as s:
            return list(
                await s.scalars(
                    select(Job)
                    .where(Job.user_id == user, Job.status == State.PENDING)
                    .order_by(Job.created_at, Job.id)
                )
            )

    async def remove(
        self, user: int, uid: int | None = None, *, confirmed: bool = False
    ) -> bool:
        if uid is None and not confirmed:
            return False
        async with self.lock, self.sessions.begin() as s:
            stmt = update(Job).where(Job.user_id == user, Job.status == State.PENDING)
            if uid is not None:
                stmt = stmt.where(Job.id == uid)
            result = await s.execute(
                stmt.values(status=State.CANCELLED).returning(Job.id)
            )
            return bool(result.first())

    async def deactivate(self) -> None:
        await self.remove(self.access.identity.owner_user_id, confirmed=True)

    async def claim(self) -> Job | None:
        async with self.lock, self.sessions.begin() as s:
            if await s.scalar(
                select(Job.id).where(
                    (Job.active_slot == 1)
                    | (
                        (Job.cleanup_pending.is_(True))
                        & (Job.status != State.DELIVERY_UNKNOWN)
                    )
                )
            ):
                return None
            job = await s.scalar(
                select(Job)
                .where(Job.status == State.PENDING)
                .order_by(Job.created_at, Job.id)
                .limit(1)
            )
            if (
                job
                and self.access.is_owner(job.user_id)
                and not self.access.owner_enabled
            ):
                job.status = State.CANCELLED
                self.wake.set()
                return None
            if job:
                job.active_slot = 1
                job.status = State.SEARCHING
                job.started_at = self.clock()
                job.deadline_at = job.started_at + timedelta(
                    seconds=self.cfg.job_deadline_seconds
                )
            return job

    async def transition(self, uid: int, state: State) -> None:
        async with self.lock, self.sessions.begin() as s:
            j = await s.get(Job, uid)
            if not j or not j.active_slot or not can_transition(State(j.status), state):
                raise Refused("stale")
            if state == State.UPLOADING:
                if not j.deadline_at or self.clock() >= j.deadline_at:
                    raise TimeoutError
                j.cancel_requested_at = None
                j.send_deadline_at = j.deadline_at + timedelta(
                    seconds=self.cfg.send_extension_seconds
                )
            if state in {
                State.FAILED,
                State.COMPLETED,
                State.CANCELLED,
                State.DELIVERY_UNKNOWN,
            }:
                j.active_slot = None
                j.cleanup_pending = state != State.DELIVERY_UNKNOWN
            j.status = state

    async def cancel(
        self,
        user: int,
        uid: int,
        *,
        stamp: datetime | None = None,
        confirm: bool = False,
    ) -> datetime | None:
        async with self.lock:
            async with self.sessions.begin() as s:
                j = await s.get(Job, uid)
                if (
                    not j
                    or j.user_id != user
                    or not j.active_slot
                    or j.status == State.UPLOADING
                ):
                    return None
                now = self.clock()
                if stamp is None:
                    j.cancel_requested_at = now
                    return now
                if j.cancel_requested_at != stamp:
                    return None
                j.cancel_requested_at = None
                if (
                    not confirm
                    or not 0
                    <= (now - stamp).total_seconds()
                    < self.cfg.cancel_confirmation_seconds
                ):
                    return None
                j.status = State.CANCELLED
                j.active_slot = None
                j.cleanup_pending = True
            self.interrupt(uid)
            return stamp

    async def shutdown(self) -> None:
        self.stopping.set()
        self.wake.set()
        async with self.lock:
            if self.task and self.current:
                async with self.sessions() as s:
                    current = await s.get(Job, self.current)
                if not current or current.status != State.UPLOADING:
                    self.interrupt(self.current)

    async def consume(self, recovered: Job | None = None) -> None:
        if self.running:
            raise RuntimeError("consumer already running")
        self.running = True
        try:
            while not self.stopping.is_set():
                self.wake.clear()
                job = recovered or await self.claim()
                recovered = None
                if self.stopping.is_set():
                    return
                if not job:
                    if not self.wake.is_set():
                        await self.wake.wait()
                    continue
                self.current = job.id
                self.task = asyncio.ensure_future(self.execute(job))
                try:
                    await self.task
                except asyncio.CancelledError:
                    parent = asyncio.current_task()
                    if parent and parent.cancelling():
                        raise
                except AttemptFailed, TimeoutError, Refused:
                    async with self.sessions() as s:
                        current = await s.get(Job, job.id)
                    if current and current.active_slot:
                        await self.transition(job.id, State.FAILED)
                finally:
                    self.task = None
                    self.current = None
                async with self.sessions() as s:
                    finished = await s.get(Job, job.id)
                if finished and finished.cleanup_pending:
                    try:
                        await self.cleanup(job.id)
                    except AttemptFailed:
                        # Block claims until a sweep signals recovery.
                        continue
        finally:
            self.running = False
