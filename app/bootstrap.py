"""Own application resources and structured background tasks."""

import asyncio
from collections.abc import Awaitable, Callable
from contextlib import AsyncExitStack

from app.config import Settings

Assembler = Callable[[AsyncExitStack, asyncio.TaskGroup], Awaitable[None]]


class ApplicationNotReadyError(RuntimeError):
    """The application's service dependencies are not assembled yet."""


async def run_application(assemble: Assembler) -> None:
    """Run an assembly within a single resource and task ownership scope."""
    async with AsyncExitStack() as stack, asyncio.TaskGroup() as group:
        await assemble(stack, group)


async def run(settings: Settings) -> None:
    """Start the application after its service dependencies are implemented."""

    async def assemble(stack: AsyncExitStack, group: asyncio.TaskGroup) -> None:
        raise ApplicationNotReadyError("Application services are not assembled yet")

    await run_application(assemble)
