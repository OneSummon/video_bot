"""Reusable and isolated HTTP sessions for external services."""

from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass

from aiohttp import ClientSession, ClientTimeout, TCPConnector
from pydantic import SecretStr

from app.config.settings import Integrations


@dataclass(frozen=True)
class HttpSessions:
    tmdb: ClientSession
    prowlarr: ClientSession
    qbittorrent: ClientSession
    tmdb_api_key: SecretStr
    qbittorrent_username: str
    qbittorrent_password: SecretStr


@asynccontextmanager
async def open_http_sessions(settings: Integrations) -> AsyncIterator[HttpSessions]:
    """Own three distinct connection pools and cookie jars."""
    async with AsyncExitStack() as stack:
        tmdb = await stack.enter_async_context(
            ClientSession(
                base_url=settings.tmdb_url.rstrip("/") + "/",
                timeout=ClientTimeout(
                    connect=settings.tmdb_connect_seconds,
                    total=settings.tmdb_total_seconds,
                ),
                connector=TCPConnector(limit=10),
            )
        )
        prowlarr = await stack.enter_async_context(
            ClientSession(
                base_url=settings.prowlarr_url.rstrip("/") + "/",
                timeout=ClientTimeout(
                    connect=settings.prowlarr_connect_seconds,
                    total=settings.prowlarr_total_seconds,
                ),
                connector=TCPConnector(limit=10),
                headers={"X-Api-Key": settings.prowlarr_api_key.get_secret_value()},
            )
        )
        qbittorrent = await stack.enter_async_context(
            ClientSession(
                base_url=settings.qbittorrent_url.rstrip("/") + "/",
                timeout=ClientTimeout(
                    connect=settings.qbittorrent_connect_seconds,
                    total=settings.qbittorrent_total_seconds,
                ),
                connector=TCPConnector(limit=4),
            )
        )
        yield HttpSessions(
            tmdb,
            prowlarr,
            qbittorrent,
            settings.tmdb_api_key,
            settings.qbittorrent_username,
            settings.qbittorrent_password,
        )
