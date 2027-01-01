"""Composition and lifecycle for private polling."""

import asyncio
import shutil
import signal
from contextlib import AsyncExitStack

from aiogram import Dispatcher
from aiogram.exceptions import TelegramAPIError
from aiohttp import ClientError, ClientTimeout
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.access import AccessController
from app.access_alerts import AccessAlert, AccessAlerts
from app.acquisition import Acquisition, Cleanup
from app.admin_notices import AdminNotices, Component, Failure, Lifecycle, NoticeStore
from app.backup import BackupKind, create_backup
from app.config import Settings
from app.database import open_database
from app.delivery import Delivery
from app.discovery import Discovery
from app.http_sessions import open_http_sessions
from app.interaction import Interaction
from app.library import Library
from app.manager import DownloadManager
from app.metadata_cache import MetadataCache
from app.migrate import upgrade
from app.models import DownloadJob
from app.navigation import Copy, Navigation, local_time
from app.prowlarr import Prowlarr
from app.redis_client import RedisUnavailable, open_redis
from app.runner import Runner
from app.scheduler import MaintenanceScheduler
from app.telegram_access import install_access
from app.telegram_client import TelegramPolling, open_telegram
from app.tmdb import Tmdb
from app.torrents import Torrents


async def assemble(
    settings: Settings, stack: AsyncExitStack, group: asyncio.TaskGroup
) -> None:
    cfg = settings.telegram
    owner = cfg.owner_user_id
    bot = await stack.enter_async_context(open_telegram(cfg))
    redis = await stack.enter_async_context(open_redis(settings.redis, probe=False))

    async def send(user: int, message: str) -> None:
        try:
            await bot.send_message(user, message, request_timeout=5)
        except TelegramAPIError:
            return

    admin = AdminNotices(owner, send, NoticeStore(redis.client))

    async def alert(a: AccessAlert) -> None:
        await send(
            owner,
            f"Попытка доступа · {local_time(a.timestamp)} · {a.user_id or 'группа'} "
            f"· {a.interaction or a.kind} · {a.count} "
            f"{a.username or ''} {a.first_name or ''} {a.last_name or ''}",
        )

    alerts = AccessAlerts(redis.client, admin, alert)
    try:
        await upgrade(settings.database)
    except Exception:
        await send(owner, "Ошибка резервной копии или миграции базы данных.")
        raise
    db = await stack.enter_async_context(open_database(settings.database.path))
    http = await stack.enter_async_context(open_http_sessions(settings.integrations))
    cache = MetadataCache(
        redis,
        alert_percent=settings.redis.alert_percent,
        stop_percent=settings.redis.stop_writes_percent,
    )
    api = Tmdb(http.tmdb, http.tmdb_api_key, cache)
    integ = settings.integrations
    search = Prowlarr(http.prowlarr, lambda source, query: integ.sources_verified)
    q = Torrents(http.qbittorrent, http.qbittorrent_username, http.qbittorrent_password)

    async def deactivate() -> None:
        await manager.deactivate()

    async def execute(job: DownloadJob) -> None:
        await runner.run(job)

    async def clear(uid: int) -> None:
        await cleanup.clear(uid)

    async def preempt() -> None:
        await send(owner, "Тестовая загрузка отменена по приоритету пользователя.")

    access = AccessController(cfg, deactivate)
    manager = DownloadManager(
        db.sessions, settings.downloads, access, execute, clear, preempt
    )
    cleanup = Cleanup(manager, q, admin)
    delivery = Delivery(bot, manager, cleanup, api)
    ui = Interaction(delivery, search)
    runner = Runner(ui, Acquisition(manager, q, cleanup, search))
    dispatcher = Dispatcher()
    install_access(dispatcher, access, alerts)
    dispatcher.include_router(ui.router())
    copy = Copy(
        redis,
        cfg.primary_user_id,
        settings.personalization_probability,
        settings.personalization_cooldown_seconds,
    )
    dispatcher.include_router(
        Discovery(api, Library(db.sessions), Navigation(redis), copy).router()
    )
    polling = TelegramPolling(bot, dispatcher, access_controls_ready=True)
    recovered = await runner.recover()
    await runner.purge()
    if recovered:
        await send(recovered.user_id, "Восстанавливаю загрузку после перезапуска.")
        await admin.lifecycle(Lifecycle.CRASH_RECOVERY)

    async def backup() -> None:
        try:
            await create_backup(
                settings.database.path, settings.database.backup_path, BackupKind.DAILY
            )
        except Exception:
            await admin.failure(Component.SQLITE, Failure.BACKUP)
            raise
        await admin.recovered(Component.SQLITE, Failure.BACKUP)

    async def disk() -> None:
        if (
            await asyncio.to_thread(shutil.disk_usage, settings.downloads.path)
        ).free < 1000000000:
            await admin.failure(Component.STORAGE, Failure.DISK_LOW)
        else:
            await admin.recovered(Component.STORAGE, Failure.DISK_LOW)

    async def memory() -> None:
        try:
            status = await cache.memory_status()
        except RedisUnavailable:
            await admin.failure(Component.REDIS, Failure.UNAVAILABLE)
            return
        await admin.recovered(Component.REDIS, Failure.UNAVAILABLE)
        if status.alert:
            await admin.failure(Component.REDIS, Failure.MEMORY_HIGH)
        else:
            await admin.recovered(Component.REDIS, Failure.MEMORY_HIGH)

    async def health() -> None:
        if not manager.running:
            await admin.failure(Component.APPLICATION, Failure.UNHANDLED)
            return
        await asyncio.to_thread((settings.database.path.parent / ".heartbeat").touch)
        try:
            await bot.get_me(request_timeout=integ.health_total_seconds)
        except TelegramAPIError:
            await admin.telegram_disconnected()
        else:
            await admin.telegram_reconnected()
        try:
            async with db.sessions() as session:
                await session.execute(text("SELECT 1"))
        except SQLAlchemyError:
            await admin.failure(Component.SQLITE, Failure.UNAVAILABLE)
        else:
            await admin.recovered(Component.SQLITE, Failure.UNAVAILABLE)
        timeout = ClientTimeout(
            total=integ.health_total_seconds, connect=integ.health_connect_seconds
        )
        for component, client, path in [
            (Component.TMDB, http.tmdb, "3/configuration"),
            (Component.PROWLARR, http.prowlarr, "api/v1/system/status"),
            (Component.QBITTORRENT, http.qbittorrent, "api/v2/app/version"),
        ]:
            params = (
                {"api_key": http.tmdb_api_key.get_secret_value()}
                if component == Component.TMDB
                else {}
            )
            try:
                async with client.get(
                    path, params=params, timeout=timeout, allow_redirects=False
                ) as response:
                    if response.status >= 400 and not (
                        component == Component.QBITTORRENT and response.status == 403
                    ):
                        response.raise_for_status()
            except ClientError, TimeoutError:
                await admin.failure(component, Failure.UNAVAILABLE)
            else:
                await admin.recovered(component, Failure.UNAVAILABLE)

    scheduler = MaintenanceScheduler(settings.scheduler)
    scheduler.register(
        {
            "cleanup_expired_jobs": runner.purge,
            "cleanup_orphaned_files": cleanup.sweep,
            "check_disk_space": disk,
            "check_redis_memory": memory,
            "check_unknown_deliveries": delivery.check,
            "send_security_summaries": alerts.flush_due,
            "check_service_health": health,
            "sqlite_backup": backup,
        }
    )
    stack.push_async_callback(scheduler.close)
    loop = asyncio.get_running_loop()
    stop = asyncio.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
        stack.callback(loop.remove_signal_handler, sig)
    scheduler.start()
    await admin.lifecycle(Lifecycle.STARTUP)
    consumer = group.create_task(manager.consume(recovered))
    expiry = group.create_task(access.monitor_expiry())
    intake = group.create_task(polling.run())
    prompts = group.create_task(delivery.check())
    tasks = (consumer, expiry, intake, prompts)
    while not stop.is_set():
        await asyncio.to_thread((settings.database.path.parent / ".heartbeat").touch)
        try:
            await asyncio.wait_for(stop.wait(), timeout=30)
        except TimeoutError:
            continue
    intake.cancel()
    expiry.cancel()
    async with asyncio.timeout(30):
        await manager.shutdown()
        _, pending = await asyncio.wait(tasks, timeout=20)
        for task in pending:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await admin.lifecycle(Lifecycle.SHUTDOWN)
