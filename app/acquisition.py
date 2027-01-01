"""One acquisition from authorized search to a validated local MP4."""

import asyncio
import re
import shutil
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath
from typing import Literal

import structlog
from aiohttp import ClientError
from sqlalchemy import select

from app.admin_notices import AdminNotices, Component, Failure
from app.job_states import JobStatus as State
from app.manager import AttemptFailed, DownloadManager
from app.matching import File, Target, season_from_folder, select_file
from app.media import (
    AudioChoiceNeeded,
    InvalidMedia,
    MissingAudio,
    OutputTooLarge,
    Selection,
    Stream,
    inspect,
    remux,
)
from app.models import DownloadJob as Job
from app.prowlarr import NoEligibleSource, Prowlarr, Release
from app.releases import Audio, Candidate, describe, rank, release_voice, voice_digest
from app.torrents import Conflict, Entry, Owned, Torrents
from app.workspace import Transfer, Workspace, fits


@dataclass(frozen=True)
class ChoiceOption:
    candidate: Candidate
    entry: Entry | None = None


class ChoiceRequired(AttemptFailed):
    """Offer explicitly selectable releases or files."""

    def __init__(
        self,
        options: list[ChoiceOption],
        *,
        files: bool = False,
        audio: bool = False,
        too_large: int | None = None,
    ) -> None:
        super().__init__("choice")
        self.options = options
        self.files = files
        self.audio = audio
        self.too_large = too_large


@dataclass(frozen=True)
class SizeFallback:
    size: int
    voice: str | None
    manual: bool

    def encode(self) -> str:
        return f"size_fallback:{self.size}:{self.voice or '-'}:{int(self.manual)}"

    @classmethod
    def parse(cls, value: str | None) -> SizeFallback | None:
        match = re.fullmatch(
            r"size_fallback:(\d{1,13}):(-|[0-9a-f]{64}):([01])", value or ""
        )
        if not match:
            return None
        return cls(
            int(match[1]), None if match[2] == "-" else match[2], match[3] == "1"
        )


class TargetTooLarge(ValueError):
    def __init__(self, size: int) -> None:
        super().__init__("target too large")
        self.size = size


def identify_output_voice(
    error: OutputTooLarge, pair: Selection, item: Candidate
) -> None:
    error.user_selected = item.audio == Audio.FOREIGN_UNVERIFIED
    if pair.audio_voice:
        error.voice = voice_digest("named:" + pair.audio_voice)
    elif not error.user_selected:
        error.voice = voice_digest(release_voice(item))


class FileChoices(Exception):
    def __init__(self, options: list[ChoiceOption]) -> None:
        self.options = options


def selectable_files(
    entries: list[Entry], item: Candidate, target: Target | None = None
) -> list[ChoiceOption]:
    options = []
    for entry in entries:
        path = PurePosixPath(entry.name.replace("\\", "/"))
        if (
            path.is_absolute()
            or ".." in path.parts
            or path.suffix.casefold() not in {".avi", ".mkv", ".mp4"}
            or not 0 < entry.size <= 2_000_000_000
            or re.search(
                r"\b(samples?|extras?|trailers?|bonus|behind the scenes|"
                r"трейлер|допы|сэмпл)\b",
                " ".join(path.parts).casefold().replace("_", " "),
            )
        ):
            continue
        options.append(ChoiceOption(item, entry))
    if target and target.season is not None:
        seasons: dict[int, list[ChoiceOption]] = {}
        for option in options:
            if not option.entry:
                continue
            path = PurePosixPath(option.entry.name.replace("\\", "/"))
            found = set()
            for part in path.parts[:-1]:
                season = season_from_folder(part)
                if season is not None:
                    found.add(season)
            if len(found) == 1:
                seasons.setdefault(next(iter(found)), []).append(option)
        if target.season in seasons:
            options = seasons[target.season]
        elif seasons:
            options = []
    return sorted(options, key=lambda x: x.entry.name.casefold() if x.entry else "")[
        :5000
    ]


TERMINAL = {State.COMPLETED, State.CANCELLED, State.FAILED}


class Cleanup:
    def __init__(
        self, manager: DownloadManager, q: Torrents, admin: AdminNotices
    ) -> None:
        self.manager = manager
        self.q = q
        self.admin = admin
        self.lock = asyncio.Lock()

    async def clear(
        self, uid: int, *, fallback: bool = False, expired: bool = False
    ) -> None:
        async with self.lock:
            async with self.manager.sessions.begin() as s:
                j = await s.get(Job, uid)
                if not j or (
                    j.status not in TERMINAL
                    and not (expired and j.status == State.DELIVERY_UNKNOWN)
                    and not (fallback and j.active_slot and j.status != State.UPLOADING)
                ):
                    return
                j.cleanup_pending = True
                digest = j.torrent_identity
                workspace = j.workspace
            work = Workspace(self.manager.cfg.path, uid)
            try:
                async with asyncio.timeout(30):
                    if digest:
                        await self.q.remove(Owned(uid, digest, work.source))
                    if workspace is not None:
                        if workspace != str(work.path):
                            raise ValueError("unexpected workspace")
                        await asyncio.to_thread(work.delete)
            except (
                ClientError,
                Conflict,
                ValueError,
                OSError,
                PermissionError,
            ) as error:
                await self.admin.failure(Component.STORAGE, Failure.CLEANUP)
                raise AttemptFailed("cleanup pending") from error
            async with self.manager.sessions.begin() as s:
                job = await s.get_one(Job, uid)
                job.torrent_identity = None
                job.cleanup_pending = False
                job.workspace = job.source_path = job.output_path = None
            self.manager.wake.set()

    async def sweep(self) -> None:
        async with self.manager.sessions() as s:
            ids = list(
                await s.scalars(
                    select(Job.id).where(
                        Job.status.in_(TERMINAL),
                        Job.workspace.is_not(None) | Job.cleanup_pending,
                    )
                )
            )
        for uid in ids:
            try:
                await self.clear(uid)
            except AttemptFailed:
                continue


@dataclass(frozen=True)
class Prepared:
    path: Path
    candidate: Candidate
    height: int
    width: int = 0


async def track(
    q: Torrents,
    key: Owned,
    entry: Entry,
    timer: Transfer,
    clock: Callable[[], float],
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> None:
    while True:
        async with asyncio.timeout(timer.limit() - clock()):
            files = await q.files(key)
        current = next((v for v in files if v.index == entry.index), None)
        if not current or current.name != entry.name or current.size != entry.size:
            raise ValueError("target changed")
        timer.update(clock(), int(current.progress * entry.size))
        if current.progress == 1:
            await q.change(key, running=False)
            return
        await sleep(min(2, max(0, timer.limit() - clock())))


class Acquisition:
    def __init__(
        self,
        manager: DownloadManager,
        q: Torrents,
        cleanup: Cleanup,
        search: Prowlarr,
        evidence: Callable[[Release], Candidate | None] | None = None,
    ) -> None:
        self.manager = manager
        self.q = q
        self.cleanup = cleanup
        self.search = search
        self.evidence = evidence
        self.cfg = manager.cfg
        self.audio_picker: (
            Callable[[int, int, list[Stream], float], Awaitable[int]] | None
        ) = None

    async def inspect_audio(
        self,
        uid: int,
        path: Path,
        audio: Audio,
        deadline: float,
        expected_voice: str | None = None,
    ) -> Selection:
        try:
            return await inspect(path, audio, deadline, expected_voice=expected_voice)
        except AudioChoiceNeeded as choice:
            if self.audio_picker is None:
                raise MissingAudio from choice
            async with self.manager.sessions() as session:
                job = await session.get_one(Job, uid)
                user = job.user_id
            selected = await self.audio_picker(uid, user, choice.tracks, deadline)
            pair = await inspect(path, audio, deadline, selected_audio=selected)
            async with self.manager.sessions.begin() as session:
                current = await session.get_one(Job, uid)
                state = SizeFallback.parse(current.error_code)
                if state and state.manual:
                    voice = (
                        voice_digest("named:" + pair.audio_voice)
                        if pair.audio_voice
                        else None
                    )
                    current.error_code = SizeFallback(state.size, voice, True).encode()
            return pair

    async def resolve(
        self,
        work: Workspace,
        key: Owned,
        item: Candidate,
        target: Target,
        selected_index: int | None = None,
    ) -> tuple[Entry, Path]:
        async with asyncio.timeout(self.cfg.metadata_seconds):
            magnet = item.release.magnetUrl or ""
            if not magnet.lower().startswith("magnet:?"):
                magnet = f"magnet:?xt={key.urn}"
            await self.q.add(key, magnet)
            while True:
                state = await self.q.require(key)
                if state.state.startswith("stopped"):
                    entries = await self.q.files(key)
                    if entries:
                        break
                await asyncio.sleep(2)
            props = await self.q.properties(key)
        files = [File(e.name, e.size) for e in entries]
        if selected_index is not None:
            options = selectable_files(entries, item)
            selected = next(
                (
                    option.entry
                    for option in options
                    if option.entry and option.entry.index == selected_index
                ),
                None,
            )
            if selected is None:
                raise ValueError("ambiguous target")
            entry = selected
        else:
            chosen = select_file(
                target,
                item.name,
                "series" if item.series else "movie",
                item.year,
                files,
            )
            if not chosen:
                kind: Literal["series", "movie"] = "series" if item.series else "movie"
                oversized = [
                    file.size
                    for file in files
                    if file.size > 2_000_000_000
                    and select_file(
                        target, item.name, kind, item.year, [file], size_limit=None
                    )
                ]
                matching_small = any(
                    select_file(target, item.name, kind, item.year, [file])
                    for file in files
                    if file.size <= 2_000_000_000
                )
                if oversized and not matching_small:
                    raise TargetTooLarge(min(oversized))
                options = selectable_files(entries, item, target)
                if options:
                    raise FileChoices(options)
                raise ValueError("ambiguous target")
            entry = entries[files.index(chosen)]
        path = await asyncio.to_thread(work.input, entry.name)
        offset = sum(e.size for e in entries if e.index < entry.index)
        total = sum(e.size for e in entries)
        unit = props.piece_size
        end = offset + entry.size
        boundary = offset % unit + min((-end) % unit, total - end)
        for retry in (False, True):
            free = (await asyncio.to_thread(shutil.disk_usage, work.root)).free
            if fits(free, entry.size, boundary):
                break
            if retry:
                raise ValueError("insufficient space")
            await self.cleanup.sweep()
        await self.q.select(key, entry.index)
        return entry, path

    async def attempt(
        self,
        uid: int,
        item: Candidate,
        target: Target,
        deadline: float,
        selected_index: int | None = None,
        expected_voice: str | None = None,
    ) -> Prepared:
        work = Workspace(self.cfg.path, uid)
        key = Owned(uid, item.identity, work.source)
        async with self.manager.lock, self.manager.sessions.begin() as s:
            job = await s.get_one(Job, uid)
            if (
                job.status != State.SEARCHING
                or key.digest in job.tried_releases
                or job.attempt_count >= self.cfg.release_attempts
            ):
                raise ValueError("stale attempt")
            conflict = await s.scalar(
                select(Job.id).where(Job.torrent_identity == key.digest)
            )
            if conflict:
                raise ValueError("retained torrent")
            job.status = State.FETCHING_METADATA
            job.tried_releases = [*job.tried_releases, key.digest]
            job.attempt_count += 1
        await asyncio.to_thread(work.create)
        await asyncio.to_thread(
            (work.path / "edition").write_text,
            f"{item.release.indexerId} {item.audio.value} {item.resolution or 0}",
        )
        async with self.manager.sessions.begin() as s:
            row = await s.get_one(Job, uid)
            row.workspace = str(work.path)
        if await self.q.find(key):
            raise Conflict("existing torrent")
        async with self.manager.sessions.begin() as s:
            row = await s.get_one(Job, uid)
            row.torrent_identity = key.digest
        entry, path = await self.resolve(work, key, item, target, selected_index)
        await self.manager.transition(uid, State.DOWNLOADING)
        async with self.manager.sessions.begin() as s:
            row = await s.get_one(Job, uid)
            row.source_path = str(path)
        clock = asyncio.get_running_loop().time
        timer = Transfer(self.cfg, deadline, clock(), entry.size)
        await self.q.change(key, running=True)
        await track(self.q, key, entry, timer, clock)
        await self.manager.transition(uid, State.VALIDATING)
        await asyncio.to_thread(work.check, path)
        pair = await self.inspect_audio(uid, path, item.audio, deadline, expected_voice)
        if not pair.direct:
            await self.manager.transition(uid, State.REMUXING)
        try:
            output = await remux(work, path, pair, item.audio, deadline)
        except OutputTooLarge as error:
            identify_output_voice(error, pair, item)
            raise
        async with self.manager.sessions.begin() as s:
            row = await s.get_one(Job, uid)
            row.output_path = str(output)
            row.error_code = None
        return Prepared(output, item, pair.height, pair.display_width)

    async def acquire(
        self, job: Job, target: Target, query: str, russian_original: bool
    ) -> Prepared:
        if not job.deadline_at:
            raise AttemptFailed("unclaimed")
        clock = asyncio.get_running_loop().time
        deadline = clock() + (job.deadline_at - self.manager.clock()).total_seconds()
        if deadline <= clock():
            raise TimeoutError
        async with asyncio.timeout_at(deadline):
            try:
                releases = await self.search.search(query, deadline)
                evidence = self.evidence or (
                    lambda release: describe(release, russian_original)
                )
                items = [
                    c
                    for r in releases
                    if (c := evidence(r)) is not None and c.release == r
                ]
            except NoEligibleSource as error:
                raise AttemptFailed("no_sources") from error
            except ValueError as error:
                raise AttemptFailed("search failed") from error
            selected_index = None
            selected_identity = None
            if job.selected_release:
                selection = job.selected_release.split(":")
                if len(selection) not in {2, 3} or (
                    len(selection) == 3 and not selection[2].isdigit()
                ):
                    raise AttemptFailed("selected_unavailable")
                selected_key = ":".join(selection[:2])
                selected_identity = selection[1]
                selected_index = int(selection[2]) if len(selection) == 3 else None
                selected_items = [
                    item
                    for item in items
                    if f"{item.release.indexerId}:{item.identity}" == selected_key
                ]
                ranked = rank(
                    selected_items,
                    target,
                    russian_original,
                    require_name=False,
                    allow_unverified_audio=True,
                )
            else:
                ranked = rank(items, target, russian_original)
            selected_candidate = ranked[0] if ranked and job.selected_release else None
            fallback_state = (
                SizeFallback.parse(job.error_code) if job.selected_release else None
            )
            fallback_target = (
                replace(target, names=(*target.names, selected_candidate.name))
                if selected_candidate
                else target
            )
            if job.selected_release and (selected_candidate or fallback_state):
                other_candidates = rank(
                    items,
                    fallback_target,
                    russian_original,
                    allow_unverified_audio=True,
                )
                ranked.extend(
                    candidate
                    for candidate in other_candidates
                    if candidate.identity != selected_identity
                )
            structlog.get_logger().info(
                "release_selection",
                component="download",
                job_id=job.id,
                found=len(releases),
                parsed=len(items),
                eligible=1 if selected_candidate else len(ranked),
            )
            if not ranked:
                if job.selected_release:
                    if fallback_state:
                        raise ChoiceRequired([], too_large=fallback_state.size)
                    raise AttemptFailed("selected_unavailable")
                alternatives = rank(
                    items, target, russian_original, allow_unverified_audio=True
                )
                if not alternatives:
                    alternatives = rank(
                        items,
                        target,
                        russian_original,
                        require_name=False,
                        allow_unverified_audio=True,
                    )
                if alternatives:
                    raise ChoiceRequired(
                        [ChoiceOption(item) for item in alternatives[:100]],
                        audio=any(
                            item.audio == Audio.FOREIGN_UNVERIFIED
                            for item in alternatives
                        ),
                    )
                raise AttemptFailed("unmatched" if releases else "empty")
            reason = "empty"
            file_options: list[ChoiceOption] = []
            too_large: int | None = fallback_state.size if fallback_state else None
            for item in ranked:
                alternate = bool(
                    job.selected_release and item.identity != selected_identity
                )
                if alternate and (
                    not fallback_state
                    or not fallback_state.voice
                    or voice_digest(release_voice(item)) != fallback_state.voice
                ):
                    continue
                async with self.manager.sessions() as s:
                    current = await s.get_one(Job, job.id)
                    if current.attempt_count >= self.cfg.release_attempts:
                        break
                    if item.identity in current.tried_releases:
                        continue
                try:
                    attempt_item = item
                    expected_voice = None
                    if alternate and fallback_state:
                        if item.audio != Audio.ORIGINAL:
                            attempt_item = replace(item, audio=Audio.FOREIGN_UNVERIFIED)
                        if fallback_state.manual:
                            expected_voice = fallback_state.voice
                    return await self.attempt(
                        job.id,
                        attempt_item,
                        fallback_target,
                        deadline,
                        None if alternate else selected_index,
                        expected_voice,
                    )
                except FileChoices as error:
                    if not file_options:
                        file_options = error.options
                    await self.cleanup.clear(job.id, fallback=True)
                    await self.manager.transition(job.id, State.SEARCHING)
                    reason = "file_unmatched"
                except (ValueError, ClientError, OSError, Conflict) as error:
                    if isinstance(error, (TargetTooLarge, OutputTooLarge)):
                        size = (
                            error.size
                            if isinstance(error, TargetTooLarge)
                            else 2_000_000_000
                        )
                        too_large = min(too_large or size, size)
                        if job.selected_release:
                            if isinstance(error, OutputTooLarge):
                                fallback_state = SizeFallback(
                                    size, error.voice, error.user_selected
                                )
                            elif not fallback_state:
                                fallback_state = SizeFallback(
                                    size, voice_digest(release_voice(item)), False
                                )
                            async with self.manager.sessions.begin() as s:
                                current = await s.get_one(Job, job.id)
                                current.error_code = fallback_state.encode()
                    reason = (
                        ("original" if russian_original else "audio")
                        if isinstance(error, MissingAudio)
                        else "size"
                        if isinstance(error, (TargetTooLarge, OutputTooLarge))
                        else "format"
                        if isinstance(error, InvalidMedia)
                        else "size"
                        if str(error) == "insufficient space"
                        else "exhausted"
                    )
                    async with self.manager.sessions() as s:
                        current = await s.get_one(Job, job.id)
                    if job.selected_release:
                        fallback_state = (
                            SizeFallback.parse(current.error_code) or fallback_state
                        )
                    diagnostic = (
                        "missing_audio"
                        if isinstance(error, MissingAudio)
                        else "target_too_large"
                        if isinstance(error, (TargetTooLarge, OutputTooLarge))
                        else "invalid_media"
                        if isinstance(error, InvalidMedia)
                        else "network"
                        if isinstance(error, ClientError)
                        else "authentication"
                        if isinstance(error, PermissionError)
                        and str(error) == "qBittorrent login failed"
                        else "filesystem"
                        if isinstance(error, OSError)
                        else str(error)
                    )
                    structlog.get_logger().warning(
                        "release_attempt_failed",
                        component="download",
                        job_id=job.id,
                        stage=str(current.status),
                        reason=diagnostic,
                    )
                    if clock() >= deadline:
                        raise TimeoutError from error
                    if current.status == State.SEARCHING:
                        continue
                    if not current.active_slot:
                        raise AttemptFailed("cancelled") from error
                    await self.cleanup.clear(job.id, fallback=True)
                    await self.manager.transition(job.id, State.SEARCHING)
        if file_options:
            raise ChoiceRequired(file_options, files=True)
        if too_large is not None:
            alternatives = rank(
                items, fallback_target, russian_original, allow_unverified_audio=True
            )
            async with self.manager.sessions() as s:
                current = await s.get_one(Job, job.id)
                tried = set(current.tried_releases)
            alternatives = [item for item in alternatives if item.identity not in tried]
            raise ChoiceRequired(
                [ChoiceOption(item) for item in alternatives[:100]],
                audio=any(
                    item.audio == Audio.FOREIGN_UNVERIFIED for item in alternatives
                ),
                too_large=too_large,
            )
        if not job.selected_release:
            alternatives = [
                item
                for item in rank(
                    items, target, russian_original, allow_unverified_audio=True
                )
                if item.audio == Audio.FOREIGN_UNVERIFIED
            ]
            if alternatives:
                raise ChoiceRequired(
                    [ChoiceOption(item) for item in alternatives[:100]], audio=True
                )
        raise AttemptFailed(reason)
