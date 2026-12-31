"""Expiring TMDB metadata with Redis memory pressure checks."""

from dataclasses import dataclass
from enum import StrEnum

from app.redis_client import RedisClient


class MetadataKind(StrEnum):
    SEARCH = "search"
    MOVIE = "movie"
    SERIES = "series"
    SEASONS = "seasons"
    EPISODES = "episodes"


DEFAULT_TTLS: dict[MetadataKind, int] = {
    MetadataKind.SEARCH: 3600,
    MetadataKind.MOVIE: 86400,
    MetadataKind.SERIES: 21600,
    MetadataKind.SEASONS: 21600,
    MetadataKind.EPISODES: 21600,
}


@dataclass(frozen=True)
class MemoryStatus:
    used_percent: float
    alert: bool
    suspend_writes: bool


class MetadataCache:
    def __init__(
        self,
        redis: RedisClient,
        *,
        alert_percent: int = 80,
        stop_percent: int = 90,
        ttls: dict[MetadataKind, int] | None = None,
    ) -> None:
        if not 0 < alert_percent < stop_percent <= 100:
            raise ValueError("invalid memory thresholds")
        self._redis = redis
        self._alert = alert_percent
        self._stop = stop_percent
        self._ttls = dict(DEFAULT_TTLS if ttls is None else ttls)
        if set(self._ttls) != set(MetadataKind) or any(
            v <= 0 for v in self._ttls.values()
        ):
            raise ValueError("invalid metadata TTLs")

    async def memory_status(self) -> MemoryStatus:
        info = await self._redis.memory()
        maximum = int(info["maxmemory"])
        if maximum <= 0:
            raise ValueError("Redis maxmemory must be configured")
        percentage = int(info["used_memory"]) * 100 / maximum
        return MemoryStatus(
            percentage, percentage >= self._alert, percentage >= self._stop
        )

    async def get(self, kind: MetadataKind, key: str) -> bytes | None:
        return await self._redis.read(f"tmdb:{kind.value}:{key}")

    async def put(
        self, kind: MetadataKind, key: str, value: bytes, *, status: int
    ) -> bool:
        if not 200 <= status < 300:
            raise ValueError("unsuccessful responses cannot be cached")
        if (await self.memory_status()).suspend_writes:
            return False
        await self._redis.write(f"tmdb:{kind.value}:{key}", value, self._ttls[kind])
        return True
