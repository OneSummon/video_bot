"""Typed boundary around APScheduler's in-memory scheduler."""

import asyncio
from collections.abc import Awaitable, Callable, Mapping

import structlog
from apscheduler.schedulers.asyncio import AsyncIOScheduler  # type: ignore[import-untyped]

from app.config.settings import Scheduler as SchedulerSettings

Job = Callable[[], Awaitable[None]]
_NAMES = (
    "cleanup_expired_jobs",
    "cleanup_orphaned_files",
    "check_disk_space",
    "check_redis_memory",
    "check_unknown_deliveries",
    "send_security_summaries",
    "check_service_health",
    "sqlite_backup",
)


class MaintenanceScheduler:
    """Own scheduler and all executing maintenance callbacks."""

    def __init__(self, settings: SchedulerSettings) -> None:
        self._settings = settings
        self._scheduler = AsyncIOScheduler(
            timezone="Asia/Yekaterinburg",
            job_defaults={"coalesce": True, "max_instances": 1},
        )
        self._active: set[asyncio.Task[object]] = set()

    def register(self, callbacks: Mapping[str, Job]) -> None:
        if set(callbacks) != set(_NAMES):
            raise ValueError("all maintenance callbacks must be provided")
        periods = {
            "cleanup_expired_jobs": 86400,
            "cleanup_orphaned_files": 3600,
            "check_disk_space": self._settings.disk_check_seconds,
            "check_redis_memory": self._settings.redis_check_seconds,
            "check_unknown_deliveries": self._settings.unknown_delivery_check_seconds,
            "send_security_summaries": self._settings.security_summary_check_seconds,
            "check_service_health": self._settings.health_check_seconds,
        }
        for name in _NAMES:

            async def invoke(callback: Job = callbacks[name]) -> None:
                task = asyncio.current_task()
                if task is not None:
                    self._active.add(task)
                try:
                    await callback()
                except Exception:
                    structlog.get_logger().exception(
                        "maintenance_failed", component="scheduler"
                    )
                finally:
                    if task is not None:
                        self._active.discard(task)

            kwargs: dict[str, object] = {
                "id": name,
                "replace_existing": True,
                "coalesce": True,
                "max_instances": 1,
            }
            if name == "sqlite_backup":
                self._scheduler.add_job(
                    invoke, "cron", hour=self._settings.backup_hour, minute=0, **kwargs
                )
            else:
                self._scheduler.add_job(
                    invoke, "interval", seconds=periods[name], **kwargs
                )

    def start(self) -> None:
        self._scheduler.start()

    async def close(self) -> None:
        if self._scheduler.running:
            self._scheduler.shutdown(wait=False)
            await asyncio.sleep(0)
        tasks = tuple(self._active)
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
