"""Scheduler registration, failure isolation and overlap."""

import asyncio
from datetime import UTC, datetime

import pytest
from apscheduler.events import EVENT_JOB_MAX_INSTANCES  # type: ignore[import-untyped]

from app.config.settings import Scheduler
from app.scheduler import _NAMES, MaintenanceScheduler


@pytest.mark.asyncio
async def test_real_scheduler_replaces_jobs_and_prevents_overlap() -> None:
    running = asyncio.Event()
    stopped = asyncio.Event()
    overlapped = asyncio.Event()
    failed = asyncio.Event()
    count = 0

    async def idle() -> None:
        return None

    async def slow() -> None:
        nonlocal count
        count += 1
        running.set()
        try:
            await asyncio.Event().wait()
        finally:
            stopped.set()

    async def fail() -> None:
        failed.set()
        raise RuntimeError("test")

    scheduler = MaintenanceScheduler(Scheduler())
    callbacks = dict.fromkeys(_NAMES, idle)
    callbacks["check_disk_space"] = slow
    callbacks["check_redis_memory"] = fail
    scheduler.register(callbacks)
    scheduler.register(callbacks)
    scheduler._scheduler.add_listener(
        lambda _: overlapped.set(), EVENT_JOB_MAX_INSTANCES
    )
    scheduler.start()
    try:
        assert len(scheduler._scheduler.get_jobs()) == 8
        scheduler._scheduler.modify_job(
            "check_disk_space", next_run_time=datetime.now(UTC)
        )
        await asyncio.wait_for(running.wait(), 3)
        scheduler._scheduler.modify_job(
            "check_disk_space", next_run_time=datetime.now(UTC)
        )
        await asyncio.wait_for(overlapped.wait(), 3)
        scheduler._scheduler.modify_job(
            "check_redis_memory", next_run_time=datetime.now(UTC)
        )
        await asyncio.wait_for(failed.wait(), 3)
        assert count == 1
        assert scheduler._scheduler.running
    finally:
        await scheduler.close()
    assert stopped.is_set()
