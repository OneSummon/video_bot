"""Search only sources verified for this request and cleanup policy."""

from collections.abc import Callable
from typing import Literal

from aiohttp import ClientSession
from pydantic import BaseModel, Field, PositiveInt, StrictBool, TypeAdapter

from app.http_retry import request_safe


class Source(BaseModel):
    id: PositiveInt
    enable: StrictBool


class Release(BaseModel):
    indexerId: PositiveInt
    title: str = Field(min_length=1)
    guid: str = Field(min_length=1)
    protocol: Literal["torrent", "usenet"]
    infoHash: str | None = None
    magnetUrl: str | None = None
    downloadUrl: str | None = None
    size: int | None = Field(default=None, ge=0)
    seeders: int | None = Field(default=None, ge=0)


class NoEligibleSource(Exception):
    message = "Нет доступных источников для этого видео."


class Prowlarr:
    def __init__(
        self, session: ClientSession, permitted: Callable[[Source, str], bool]
    ) -> None:
        self.session = session
        self.permitted = permitted

    async def enabled(self, query: str, deadline: float) -> set[int]:
        sources = await self.sources(deadline)
        return {s.id for s in sources if s.enable and self.permitted(s, query)}

    async def sources(self, deadline: float) -> list[Source]:
        response = await request_safe(
            self.session, "GET", "api/v1/indexer", deadline=deadline
        )
        async with response:
            response.raise_for_status()
            sources = TypeAdapter(list[Source]).validate_python(await response.json())
        return sources

    async def search(self, query: str, deadline: float) -> list[Release]:
        eligible = await self.enabled(query, deadline)
        if not eligible:
            raise NoEligibleSource
        params = {"query": query, "type": "search"}
        params.update(
            {f"indexerIds[{i}]": str(uid) for i, uid in enumerate(sorted(eligible))}
        )
        response = await request_safe(
            self.session, "GET", "api/v1/search", deadline=deadline, params=params
        )
        async with response:
            response.raise_for_status()
            releases = TypeAdapter(list[Release]).validate_python(await response.json())
        return [
            r for r in releases if r.indexerId in eligible and r.protocol == "torrent"
        ]
