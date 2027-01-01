"""Execution, restart checkpoints and durable retention."""

import asyncio
from datetime import timedelta
from pathlib import Path

from aiogram.exceptions import TelegramAPIError
from aiohttp import ClientError
from sqlalchemy import delete, select

from app.acquisition import (
    TERMINAL,
    Acquisition,
    ChoiceRequired,
    Prepared,
    SizeFallback,
    identify_output_voice,
    track,
)
from app.admin_notices import Component, Failure
from app.delivery import Media
from app.interaction import Interaction
from app.job_states import JobStatus as State
from app.manager import AttemptFailed
from app.matching import Target
from app.media import OutputTooLarge, remux
from app.models import DownloadJob as Job
from app.models import Title
from app.prowlarr import Release
from app.releases import Audio, Candidate
from app.tmdb import Series
from app.torrents import Conflict, Owned
from app.workspace import Transfer, Workspace

AUDIO = {
    Audio.UNVERIFIED: "Русский оригинал (предположительно)",
    Audio.FOREIGN_UNVERIFIED: "Озвучка выбрана пользователем",
    Audio.OFFICIAL: "Официальный дубляж",
    Audio.DUB: "Полный дубляж",
    Audio.ORIGINAL: "Русский оригинал",
}


class Runner:
    def __init__(self, ui: Interaction, acquisition: Acquisition) -> None:
        self.ui = ui
        self.a = acquisition
        self.a.audio_picker = ui.choose_audio
        self.m = ui.m
        self.d = ui.d

    async def resume(self, j: Job, deadline: float) -> Prepared:
        if not j.torrent_identity or not j.source_path or not j.started_at:
            raise ValueError("incomplete checkpoint")
        w = Workspace(self.m.cfg.path, j.id)
        key = Owned(j.id, j.torrent_identity, w.source)
        path = await asyncio.to_thread(w.check, Path(j.source_path))
        source, audio, *_ = (
            await asyncio.to_thread((w.path / "edition").read_text)
        ).split()
        item = Candidate(
            Release(
                indexerId=int(source),
                title="retained",
                guid=key.digest,
                protocol="torrent",
                infoHash=key.digest,
            ),
            "",
            0,
            j.season_number is not None,
            Audio(audio),
        )
        if j.status == State.DOWNLOADING:
            entries = await self.a.q.files(key)
            target = next(
                (e for e in entries if w.source / e.name == path and e.priority), None
            )
            if not target:
                raise ValueError("lost target")
            clock = asyncio.get_running_loop().time
            timer = Transfer(
                self.m.cfg,
                deadline,
                clock() - (self.m.clock() - j.started_at).total_seconds(),
                target.size,
            )
            if target.progress:
                timer.received = int(target.size * target.progress)
                timer.changed = clock()
            if target.progress < 1:
                await self.a.q.change(key, running=True)
                await track(self.a.q, key, target, timer, clock)
            else:
                await self.a.q.change(key, running=False)
            await self.m.transition(j.id, State.VALIDATING)
        fallback = SizeFallback.parse(j.error_code)
        expected_voice = fallback.voice if fallback and fallback.manual else None
        pair = await self.a.inspect_audio(
            j.id, path, item.audio, deadline, expected_voice
        )
        if not pair.direct:
            if j.status != State.REMUXING:
                await self.m.transition(j.id, State.REMUXING)
            await asyncio.to_thread(w.check, w.output)
            await asyncio.to_thread(w.output.unlink, missing_ok=True)
        try:
            result = await remux(w, path, pair, item.audio, deadline)
        except OutputTooLarge as error:
            identify_output_voice(error, pair, item)
            raise
        return Prepared(result, item, pair.height, pair.display_width)

    async def prepare(
        self, j: Job, t: Title, deadline: float
    ) -> tuple[Prepared, Media]:
        episode = ""
        if j.status in {State.DOWNLOADING, State.VALIDATING, State.REMUXING}:
            try:
                ready = await self.resume(j, deadline)
            except OutputTooLarge as error:
                state = SizeFallback(2_000_000_000, error.voice, error.user_selected)
                async with self.m.sessions.begin() as s:
                    current = await s.get_one(Job, j.id)
                    current.error_code = state.encode()
                j.error_code = state.encode()
                await self.a.cleanup.clear(j.id, fallback=True)
                await self.m.transition(j.id, State.SEARCHING)
                j.status = State.SEARCHING
            except ValueError, OSError, Conflict:
                await self.a.cleanup.clear(j.id, fallback=True)
                await self.m.transition(j.id, State.SEARCHING)
                j.status = State.SEARCHING
        if j.status == State.FETCHING_METADATA:
            await self.a.cleanup.clear(j.id, fallback=True)
            await self.m.transition(j.id, State.SEARCHING)
            j.status = State.SEARCHING
        if j.status == State.SEARCHING:
            api = self.d.api
            info = await api.title(
                "movie" if t.media_type == "movie" else "tv", t.tmdb_id
            )
            if not info.original_language or not t.release_year:
                raise AttemptFailed("empty")
            year = None
            absolute_episode = None
            if (
                isinstance(info, Series)
                and j.season_number is not None
                and j.episode_number
            ):
                season = next(
                    (v for v in info.seasons if v.season_number == j.season_number),
                    None,
                )
                if season and season.air_date:
                    year = season.air_date.year
                previous = sorted(
                    (v for v in info.seasons if 0 < v.season_number < j.season_number),
                    key=lambda v: v.season_number,
                )
                if [v.season_number for v in previous] == list(
                    range(1, j.season_number)
                ) and all(v.episode_count > 0 for v in previous):
                    absolute_episode = (
                        sum(v.episode_count for v in previous) + j.episode_number
                    )
                ep = await api.episode(t.tmdb_id, j.season_number, j.episode_number)
                episode = ep.name or ""
            names = tuple(v for v in (t.localized_title, t.original_title) if v)
            if not names:
                raise AttemptFailed("empty")
            target = Target(
                names,
                t.release_year,
                j.season_number,
                j.episode_number,
                year,
                absolute_episode,
            )
            ready = await self.a.acquire(
                j, target, names[0], info.original_language == "ru"
            )
        size = (await asyncio.to_thread(ready.path.stat)).st_size
        media = Media(
            source=ready.candidate.release.indexerId,
            audio=AUDIO[ready.candidate.audio],
            resolution=f"{ready.height}p",
            size=size,
            width=ready.width or None,
            height=ready.height or None,
            episode_name=episode,
        )
        workspace = Workspace(self.m.cfg.path, j.id)
        await asyncio.to_thread(
            (workspace.path / "delivery.json").write_bytes,
            media.model_dump_json().encode(),
        )
        async with self.m.sessions.begin() as s:
            current = await s.get_one(Job, j.id)
            current.output_path = str(ready.path)
        return ready, media

    async def run(self, j: Job) -> None:
        async with self.m.sessions() as s:
            t = await s.get_one(Title, j.title_id)
        if not j.deadline_at:
            raise AttemptFailed("deadline")
        clock = asyncio.get_running_loop().time
        deadline = clock() + (j.deadline_at - self.m.clock()).total_seconds()
        watcher = asyncio.create_task(self.ui.watch(j.id))
        try:
            async with asyncio.timeout_at(deadline):
                if deadline <= clock():
                    raise TimeoutError
                until = None
                while True:
                    try:
                        ready, media = await self.prepare(j, t, deadline)
                        break
                    except ClientError:
                        until = until or min(
                            deadline, clock() + self.m.cfg.service_recovery_seconds
                        )
                        if clock() >= until:
                            raise AttemptFailed("service") from None
                        await asyncio.sleep(min(2, until - clock()))
            self.ui.details[j.id] = media.audio + " · " + media.resolution
            if ready.candidate.release.indexerId not in await self.ui.search.enabled(
                t.localized_title or "", deadline
            ):
                raise AttemptFailed("empty")
            await self.m.transition(j.id, State.UPLOADING)
            async with self.m.sessions() as s:
                live = await s.get_one(Job, j.id)
            await self.d.deliver(live, t, media, ready.path.as_uri())
        except (
            AttemptFailed,
            ClientError,
            TimeoutError,
            ValueError,
            OSError,
            TelegramAPIError,
            Conflict,
        ) as e:
            reason = "deadline" if isinstance(e, TimeoutError) else str(e)
            async with self.m.sessions() as s:
                failed = await s.get_one(Job, j.id)
            if failed.active_slot:
                await self.m.transition(j.id, State.FAILED)
                if failed.attempt_count >= self.m.cfg.release_attempts:
                    await self.a.cleanup.admin.failure(
                        Component.APPLICATION, Failure.ATTEMPTS
                    )
                try:
                    if isinstance(e, ChoiceRequired):
                        await self.ui.report(
                            failed,
                            t,
                            reason,
                            e.options,
                            files=e.files,
                            audio=e.audio,
                            too_large=e.too_large,
                        )
                    else:
                        await self.ui.report(failed, t, reason)
                except TelegramAPIError:
                    return
        finally:
            watcher.cancel()
            await asyncio.gather(watcher, return_exceptions=True)

    async def recover(self) -> Job | None:
        await self.m.deactivate()
        await self.a.cleanup.sweep()
        async with self.m.sessions() as s:
            active = await s.scalar(select(Job).where(Job.active_slot == 1))
        if active and active.status == State.UPLOADING:
            await self.d.uncertain(active.id)
            return None
        return active

    async def purge(self) -> None:
        cutoff = self.m.clock() - timedelta(hours=48)
        async with self.m.sessions.begin() as s:
            await s.execute(
                delete(Job).where(
                    Job.status.in_(TERMINAL),
                    Job.cleanup_pending.is_(False),
                    Job.workspace.is_(None),
                    Job.created_at <= cutoff,
                    (Job.send_deadline_at.is_(None) | (Job.send_deadline_at <= cutoff)),
                    (Job.deadline_at.is_(None) | (Job.deadline_at <= cutoff)),
                    (Job.unknown_at.is_(None) | (Job.unknown_at <= cutoff)),
                )
            )
