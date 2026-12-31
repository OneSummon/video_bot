"""Verify ownership and cleanup of application resources and tasks."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager

import pytest

from app.bootstrap import run_application


@asynccontextmanager
async def resource(name: str, events: list[str]) -> AsyncIterator[None]:
    events.append(f"open {name}")
    try:
        yield
    finally:
        events.append(f"close {name}")


@pytest.mark.asyncio
async def test_failed_startup_closes_acquired_resources() -> None:
    events: list[str] = []

    async def assemble(stack: AsyncExitStack, group: asyncio.TaskGroup) -> None:
        await stack.enter_async_context(resource("first", events))
        await stack.enter_async_context(resource("second", events))
        raise RuntimeError("startup failed")

    with pytest.raises(ExceptionGroup) as caught:
        await run_application(assemble)
    assert any(isinstance(error, RuntimeError) for error in caught.value.exceptions)
    assert events == ["open first", "open second", "close second", "close first"]


@pytest.mark.asyncio
async def test_cancellation_drains_task_before_closing_resource() -> None:
    events: list[str] = []
    started = asyncio.Event()

    async def worker() -> None:
        events.append("worker started")
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            events.append("worker stopped")

    async def assemble(stack: AsyncExitStack, group: asyncio.TaskGroup) -> None:
        await stack.enter_async_context(resource("first", events))
        group.create_task(worker())
        await asyncio.Event().wait()

    task = asyncio.create_task(run_application(assemble))
    await asyncio.wait_for(started.wait(), 3)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert events == ["open first", "worker started", "worker stopped", "close first"]


@pytest.mark.asyncio
async def test_child_failure_cancels_sibling_before_resource_close() -> None:
    events: list[str] = []
    started = asyncio.Event()

    async def sibling() -> None:
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            events.append("sibling stopped")

    async def fail() -> None:
        await started.wait()
        raise RuntimeError("child failed")

    async def assemble(stack: AsyncExitStack, group: asyncio.TaskGroup) -> None:
        await stack.enter_async_context(resource("first", events))
        group.create_task(sibling())
        group.create_task(fail())

    with pytest.raises(ExceptionGroup) as caught:
        await run_application(assemble)
    assert any(isinstance(error, RuntimeError) for error in caught.value.exceptions)
    assert events == ["open first", "sibling stopped", "close first"]
