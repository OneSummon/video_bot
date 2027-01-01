"""qBittorrent 5. Mutations are never blindly retried."""

import asyncio
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from aiohttp import ClientConnectionError, ClientPayloadError, ClientSession
from pydantic import BaseModel, Field, PositiveInt, SecretStr, TypeAdapter

from app.http_retry import request_safe


class Torrent(BaseModel):
    hash: str
    tags: str
    save_path: str
    state: str


class Entry(BaseModel):
    index: int = Field(ge=0)
    name: str
    size: int = Field(ge=0)
    progress: float = Field(ge=0, le=1)
    priority: int
    piece_range: tuple[int, int]


class Properties(BaseModel):
    piece_size: PositiveInt


@dataclass(frozen=True)
class Owned:
    job: int
    digest: str
    source: Path

    @property
    def urn(self) -> str:
        return (
            "urn:btmh:1220" if len(self.digest) == 64 else "urn:btih:"
        ) + self.digest

    @property
    def tag(self) -> str:
        return f"video_bot_{self.job}"


class Conflict(RuntimeError):
    """Foreign identity or unconfirmed operation."""


class Torrents:
    def __init__(self, session: ClientSession, user: str, password: SecretStr) -> None:
        self.session = session
        self.user = user
        self.password = password
        self.ready = False

    async def login(self) -> None:
        async with self.session.post(
            "api/v2/auth/login",
            data={"username": self.user, "password": self.password.get_secret_value()},
            allow_redirects=False,
        ) as response:
            response.raise_for_status()
            if response.status != 204 and (await response.text()).strip() != "Ok.":
                raise PermissionError("qBittorrent login failed")
            self.ready = True

    async def read[T](self, route: str, schema: TypeAdapter[T], **params: str) -> T:
        if not self.ready:
            await self.login()
        response = await request_safe(
            self.session,
            "GET",
            "api/v2/torrents/" + route,
            params=params,
            deadline=time.monotonic() + 3 * (self.session.timeout.total or 5) + 4,
            renew=self.login,
        )
        async with response:
            if response.status == 403:
                self.ready = False
            response.raise_for_status()
            return schema.validate_python(await response.json())

    async def mutate(self, route: str, **data: str) -> None:
        try:
            async with self.session.post(
                "api/v2/torrents/" + route, data=data, allow_redirects=False
            ) as response:
                if response.status == 403:
                    self.ready = False
                response.raise_for_status()
                if (await response.text()).strip() == "Fails.":
                    raise Conflict("rejected")
        except ClientConnectionError, ClientPayloadError, TimeoutError:
            # Each caller verifies the resulting remote state.
            return

    async def find(self, key: Owned) -> Torrent | None:
        rows = await self.read("info", TypeAdapter(list[Torrent]), hashes=key.digest)
        if not rows:
            return None
        row = rows[0]
        if (
            len(rows) != 1
            or row.hash.lower() != key.digest
            or key.tag not in {t.strip() for t in row.tags.split(",")}
            or Path(row.save_path) != key.source
        ):
            raise Conflict("ownership mismatch")
        return row

    async def require(self, key: Owned) -> Torrent:
        row = await self.find(key)
        if not row:
            raise Conflict("missing torrent")
        return row

    async def add(self, key: Owned, magnet: str) -> None:
        url = urlsplit(magnet)
        if (
            url.scheme != "magnet"
            or magnet.splitlines() != [magnet]
            or [x.lower() for x in parse_qs(url.query).get("xt", [])] != [key.urn]
        ):
            raise ValueError("unverified magnet")
        if await self.find(key):
            raise Conflict("already present")
        await self.mutate(
            "add",
            urls=magnet,
            tags=key.tag,
            savepath=str(key.source),
            autoTMM="false",
            stopCondition="MetadataReceived",
            stopped="false",
        )
        await self.wait(key, "added")

    async def wait(self, key: Owned, state: str) -> None:
        for _ in range(20):
            row = await self.find(key)
            if row is None:
                if state == "removed":
                    return
            elif state == "added" or (
                state in {"stop", "start"}
                and row.state.startswith("stopped") == (state == "stop")
            ):
                return
            await asyncio.sleep(0.2)
        raise Conflict("operation not confirmed")

    async def files(self, key: Owned) -> list[Entry]:
        await self.require(key)
        return await self.read("files", TypeAdapter(list[Entry]), hash=key.digest)

    async def properties(self, key: Owned) -> Properties:
        await self.require(key)
        return await self.read("properties", TypeAdapter(Properties), hash=key.digest)

    async def select(self, key: Owned, index: int) -> None:
        entries = await self.files(key)
        if index not in {e.index for e in entries}:
            raise Conflict("missing target")
        for priority in (0, 1):
            ids = "|".join(
                str(e.index) for e in entries if (e.index == index) == bool(priority)
            )
            if ids:
                await self.require(key)
                await self.mutate(
                    "filePrio", hash=key.digest, id=ids, priority=str(priority)
                )
        check = await self.files(key)
        if {e.index for e in check if e.priority} != {index}:
            raise Conflict("selection failed")

    async def change(self, key: Owned, *, running: bool) -> None:
        row = await self.require(key)
        action = "start" if running else "stop"
        if row.state.startswith("stopped") == running:
            await self.mutate(action, hashes=key.digest)
            await self.wait(key, action)

    async def remove(self, key: Owned) -> None:
        if await self.find(key):
            await self.change(key, running=False)
            await self.require(key)
            await self.mutate("delete", hashes=key.digest, deleteFiles="false")
            await self.wait(key, "removed")
