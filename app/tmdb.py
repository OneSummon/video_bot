"""Validated TMDB reads with optional Redis caching."""

import time
from datetime import date
from hashlib import sha256
from typing import Annotated, Literal

from aiohttp import ClientSession
from pydantic import (
    BaseModel,
    Field,
    PositiveInt,
    SecretStr,
    field_validator,
)
from redis.exceptions import RedisError

from app.http_retry import request_safe
from app.metadata_cache import MetadataCache, MetadataKind
from app.redis_client import RedisUnavailable, RedisWriteRejected

type Kind = Literal["movie", "tv"]
type Name = Annotated[str, Field(min_length=1)]


class Named(BaseModel):
    name: Name


class Episode(BaseModel):
    episode_number: PositiveInt
    name: str | None = None
    air_date: date | None = None

    @field_validator("air_date", mode="before")
    @classmethod
    def blank(cls, value: object) -> object:
        return value or None


class Season(BaseModel):
    season_number: int = Field(ge=0)
    episode_count: int = Field(ge=0)
    air_date: date | None = None


class SeasonDetails(BaseModel):
    season_number: int = Field(ge=0)
    episodes: list[Episode]


class Common(BaseModel):
    original_language: str | None = None
    id: PositiveInt
    poster_path: str | None = Field(default=None, pattern=r"^/[\w.-]+$")
    overview: str | None = None
    vote_average: float | None = None
    genres: list[Named] = Field(default_factory=list)
    production_countries: list[Named] = Field(default_factory=list)

    @field_validator(
        "release_date",
        "first_air_date",
        "last_air_date",
        mode="before",
        check_fields=False,
    )
    @classmethod
    def blank(cls, value: object) -> object:
        return None if value == "" else value


class Movie(Common):
    title: Name
    original_title: str | None = None
    release_date: date | None = None
    runtime: int | None = None


class Series(Common):
    name: Name
    original_name: str | None = None
    first_air_date: date | None = None
    last_air_date: date | None = None
    in_production: bool | None = None
    status: str | None = None
    number_of_seasons: int | None = None
    number_of_episodes: int | None = None
    episode_run_time: list[int] = Field(default_factory=list)
    seasons: list[Season] = Field(default_factory=list)


class FilmHit(Movie):
    media_type: Literal["movie"]


class TvHit(Series):
    media_type: Literal["tv"]


class Person(BaseModel):
    media_type: Literal["person"]


class Count(BaseModel):
    total_results: int = Field(ge=0)


class Results(BaseModel):
    total_results: int = Field(ge=0)
    total_pages: int = Field(ge=0)
    results: list[FilmHit | TvHit | Person]


class Tmdb:
    def __init__(
        self, session: ClientSession, key: SecretStr, cache: MetadataCache | None = None
    ) -> None:
        self.session = session
        self.key = key
        self.cache = cache

    async def _read[T: BaseModel](
        self, model: type[T], kind: MetadataKind, path: str, **params: str
    ) -> T:
        key = sha256(str((path, params)).encode()).hexdigest()
        if self.cache:
            try:
                data = await self.cache.get(kind, key)
                if data:
                    return model.model_validate_json(data)
            except RedisUnavailable, RedisError, ValueError:
                data = None
        response = await request_safe(
            self.session,
            "GET",
            "3/" + path,
            deadline=time.monotonic() + 30,
            params=dict(params, language="ru-RU", api_key=self.key.get_secret_value()),
        )
        async with response:
            response.raise_for_status()
            value = model.model_validate(await response.json())
            if path.startswith(("movie/", "tv/")):
                parts = path.split("/")
                if isinstance(value, Common) and value.id != int(parts[1]):
                    raise ValueError("wrong title")
                if isinstance(value, SeasonDetails) and value.season_number != int(
                    parts[3]
                ):
                    raise ValueError("wrong season")
                if isinstance(value, Episode) and value.episode_number != int(parts[5]):
                    raise ValueError("wrong episode")
        if self.cache:
            try:
                await self.cache.put(
                    kind, key, value.model_dump_json().encode(), status=response.status
                )
            except RedisUnavailable, RedisWriteRejected, RedisError:
                return value
        return value

    async def title_count(self, query: str) -> int:
        movies = await self._read(
            Count, MetadataKind.SEARCH, "search/movie", query=query
        )
        series = await self._read(Count, MetadataKind.SEARCH, "search/tv", query=query)
        return movies.total_results + series.total_results

    async def search(self, query: str, page: int = 1) -> Results:
        return await self._read(
            Results, MetadataKind.SEARCH, "search/multi", query=query, page=str(page)
        )

    async def title(self, kind: Kind, uid: int) -> Movie | Series:
        if kind == "tv":
            return await self._read(Series, MetadataKind.SERIES, f"tv/{uid}")
        return await self._read(Movie, MetadataKind.MOVIE, f"movie/{uid}")

    async def season(self, uid: int, number: int) -> SeasonDetails:
        return await self._read(
            SeasonDetails, MetadataKind.SEASONS, f"tv/{uid}/season/{number}"
        )

    async def episode(self, uid: int, season: int, number: int) -> Episode:
        return await self._read(
            Episode, MetadataKind.EPISODES, f"tv/{uid}/season/{season}/episode/{number}"
        )
