"""Private navigation and Russian copy."""

import secrets
from collections.abc import Callable
from datetime import datetime
from typing import Literal
from zoneinfo import ZoneInfo

from aiogram.filters.callback_data import CallbackData
from pydantic import BaseModel, Field
from redis.exceptions import RedisError

from app.redis_client import RedisClient, RedisUnavailable, RedisWriteRejected

_DRAW = secrets.SystemRandom().random
LOCAL = ZoneInfo("Asia/Yekaterinburg")
HOME = "🍿 Привет! Что будем смотреть сегодня?\nОтправь название фильма или сериала 👇"  # noqa: RUF001


class Nav(CallbackData, prefix="n"):
    action: Literal[
        "home",
        "search",
        "results",
        "favorites",
        "history",
        "clear",
        "confirm",
        "card",
        "add",
        "remove",
        "seasons",
        "episodes",
        "locked",
        "noop",
    ]
    origin: Literal["results", "favorites", "history"] = "results"
    offset: int = Field(default=1, ge=1)
    kind: Literal["movie", "tv"] = "movie"
    title: int = Field(default=0, ge=0)
    season: int = Field(default=0, ge=0)
    page: int = Field(default=1, ge=1, le=100000000)


class RequestVideo(CallbackData, prefix="video"):
    title: int = Field(gt=0)
    season: int | None = Field(default=None, ge=0)
    episode: int | None = Field(default=None, gt=0)


class Origin(BaseModel):
    query: str
    page: int = Field(gt=0)


class Navigation:
    def __init__(self, redis: RedisClient) -> None:
        self.redis = redis

    async def save(self, user: int, message: int, origin: Origin) -> bool:
        try:
            await self.redis.write(
                f"nav:{user}:{message}", origin.model_dump_json().encode(), 86400
            )
        except RedisUnavailable, RedisWriteRejected:
            return False
        return True

    async def load(self, user: int, message: int) -> Origin | None:
        try:
            raw = await self.redis.read(f"nav:{user}:{message}")
            return Origin.model_validate_json(raw) if raw else None
        except RedisUnavailable, ValueError:
            return None


def local_time(value: datetime) -> str:
    if value.utcoffset() is None:
        raise ValueError("timezone required")
    return value.astimezone(LOCAL).strftime("%d.%m.%Y %H:%M")


class Copy:
    def __init__(
        self,
        redis: RedisClient,
        primary: int,
        probability: float = 0.3,
        cooldown: int = 1800,
        draw: Callable[[], float] = _DRAW,
    ) -> None:
        self.redis = redis
        self.primary = primary
        self.probability = probability
        self.cooldown = cooldown
        self.draw = draw

    async def render(self, user: int, context: str, ordinary: str) -> str:
        if (
            user != self.primary
            or context not in {"greeting", "menu", "wish"}
            or self.draw() >= self.probability
        ):
            return ordinary
        key = f"copy:{user}"
        try:
            if not await self.redis.client.set(key, b"1", ex=self.cooldown, nx=True):
                return ordinary
            last = await self.redis.read(key + ":last")
            phrase = "Солнышко" if last != b"1" else "Радость моя"
            await self.redis.client.set(key + ":last", b"1" if last != b"1" else b"2")
        except RedisError, RedisUnavailable:
            return ordinary
        return f"{phrase} ❤️\n{ordinary}"
