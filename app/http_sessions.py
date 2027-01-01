"""Reusable and isolated HTTP sessions for external services."""

import socket
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from ipaddress import IPv4Address, ip_address

from aiohttp import ClientSession, ClientTimeout, TCPConnector
from aiohttp.abc import ResolveResult
from aiohttp.resolver import ThreadedResolver
from pydantic import SecretStr

from app.config.settings import Integrations


class TmdbResolver(ThreadedResolver):
    """Use HTTPS DNS only when the public TMDB API has no public address."""

    def __init__(self, dns: ClientSession) -> None:
        super().__init__()
        self.dns = dns

    async def resolve(
        self, host: str, port: int = 0, family: socket.AddressFamily = socket.AF_INET
    ) -> list[ResolveResult]:
        if host != "api.themoviedb.org":
            return await super().resolve(host, port, family)
        try:
            addresses = await super().resolve(host, port, family)
        except socket.gaierror:
            addresses = []
        public = [a for a in addresses if ip_address(a["host"]).is_global]
        if public:
            return public
        async with self.dns.get(
            "https://dns.google/resolve",
            params={"name": host, "type": "A"},
            allow_redirects=False,
        ) as response:
            response.raise_for_status()
            payload = await response.json(content_type=None)
        result = []
        for record in payload.get("Answer", []):
            if record.get("type") != 1:
                continue
            address = IPv4Address(record["data"])
            if address.is_global and not address.is_multicast:
                result.append(
                    ResolveResult(
                        hostname=host,
                        host=str(address),
                        port=port,
                        family=socket.AF_INET,
                        proto=socket.IPPROTO_TCP,
                        flags=socket.AI_NUMERICHOST,
                    )
                )
        if not result:
            raise OSError("TMDB has no public address")
        return result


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
    """Own distinct connection pools and cookie jars."""
    async with AsyncExitStack() as stack:
        dns = await stack.enter_async_context(
            ClientSession(timeout=ClientTimeout(total=3))
        )
        tmdb = await stack.enter_async_context(
            ClientSession(
                base_url=settings.tmdb_url.rstrip("/") + "/",
                timeout=ClientTimeout(
                    connect=settings.tmdb_connect_seconds,
                    total=settings.tmdb_total_seconds,
                ),
                connector=TCPConnector(limit=10, resolver=TmdbResolver(dns)),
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
