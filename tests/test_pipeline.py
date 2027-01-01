import asyncio
import sys
import time
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
import pytest_asyncio
from aiohttp import ClientSession, web
from aiohttp.test_utils import TestServer
from pydantic import SecretStr

from app.access import AccessController
from app.acquisition import (
    Acquisition,
    ChoiceRequired,
    Cleanup,
    SizeFallback,
    TargetTooLarge,
    selectable_files,
    track,
)
from app.config.settings import Downloads, Telegram
from app.database import Base, open_database
from app.job_states import JobStatus as State
from app.manager import AttemptFailed, DownloadManager, Refused
from app.matching import Target
from app.media import (
    AudioChoiceNeeded,
    InvalidMedia,
    MissingAudio,
    OutputTooLarge,
    Selection,
    Stream,
    eligible,
    inspect,
    remux,
    run,
)
from app.models import DownloadJob, Title, User
from app.prowlarr import Release
from app.releases import (
    Audio,
    Candidate,
    classify,
    rank,
    track_attribution,
    voice_attribution,
    voice_digest,
)
from app.torrents import Conflict, Entry, Owned, Properties, Torrents
from app.workspace import Transfer, Workspace, duration, fits, send_limit


def candidate(
    i: int, seeds: int | None = 4, audio: Audio = Audio.OFFICIAL, height: int = 720
) -> Candidate:
    return Candidate(
        Release(
            indexerId=i,
            title="Film",
            guid="x",
            protocol="torrent",
            infoHash=f"{i:040x}",
            seeders=seeds,
        ),
        "Film",
        2020,
        False,
        audio,
        height,
    )


def test_ranking() -> None:
    assert voice_attribution("Film | Audio: Studio Alpha") == "studio alpha"
    assert track_attribution("Studio Alpha") == "studio alpha"
    assert track_attribution("Russian AAC 5.1") is None
    assert voice_attribution("Film | Audio: HD 1080p") is None
    assert voice_attribution("Film | Audio: Studio Unknown") is None
    assert voice_attribution("Film | Audio: English 5.1") is None
    assert voice_attribution("Film | P-Studio Alpha") == "p studio alpha"
    assert voice_attribution("Film | D-Studio Alpha") == "d studio alpha"
    assert track_attribution("P-Studio Alpha") == "p studio alpha"
    assert voice_attribution("Film | P-Studio Alpha, Studio Beta") is None
    assert voice_attribution("Film | Audio: Russian voice-over") is None
    assert voice_attribution("Film | Audio: Studio Alpha, Studio Beta") is None
    assert voice_attribution("Film | P, P2, A | Audio: Studio Alpha") is None
    assert voice_attribution("Film | Audio: RUS dub") is None
    assert voice_attribution("Film | Audio: Studio Alpha …") is None
    assert classify("официальный дубляж", False) == Audio.OFFICIAL
    assert classify("дубляж", False) == Audio.DUB
    assert classify("original", True) == Audio.ORIGINAL
    for text in ["voice-over", "оригинал дубляж", "MVO", ""]:
        assert classify(text, False) is None
    items = [
        candidate(1, 1, height=480),
        candidate(2, 9, Audio.DUB, 1080),
        candidate(3, None),
        candidate(4, 2, Audio.DUB),
        candidate(5, 3),
        candidate(5, 9),
    ]
    assert [
        c.release.indexerId for c in rank(items, Target(("Film",), 2020), False)
    ] == [5, 1, 2]
    stream = Stream(index=0, codec_type="audio", codec_name="aac")
    assert eligible(stream, 1, Audio.DUB)
    assert not eligible(stream, 2, Audio.DUB)
    for tags in [{"language": "eng"}, {"language": "rus", "title": "MVO"}]:
        stream.tags = tags
        assert not eligible(stream, 1, Audio.DUB)


def test_storage_and_time(tmp_path: Path) -> None:
    cfg = Downloads()
    assert [duration(size * 1000000, cfg) for size in (100, 750, 2000)] == [
        300,
        600,
        1600,
    ]
    assert fits(1000000210, 100, 10)
    assert not fits(1000000209, 100, 10)
    assert fits(1000000010, 100, 10, remux=False, existing=100)
    timer = Transfer(cfg, 1800, 0, 750000000)
    assert timer.limit() == 120
    timer.update(119, 1)
    timer.update(200, 1)
    assert timer.limit() == 299
    with pytest.raises(TimeoutError):
        timer.update(299, 2)
    assert send_limit(1799, 1800, cfg) == 2400
    with pytest.raises(TimeoutError):
        send_limit(1800, 1800, cfg)
    work = Workspace(tmp_path, 1)
    work.create()
    (work.source / "escape").symlink_to(tmp_path)
    for name in (str(tmp_path / "file"), "../file", "escape/file"):
        with pytest.raises(ValueError):
            work.input(name)
    work.delete()
    assert tmp_path.exists()


@pytest.mark.asyncio
async def test_children_and_real_media(tmp_path: Path) -> None:
    deadline = time.monotonic() + 15
    assert (
        await run(
            sys.executable,
            "-c",
            "import sys;print(sys.argv[1])",
            "a; b",
            deadline=deadline,
        )
        == b"a; b\n"
    )
    with pytest.raises(InvalidMedia):
        await run(sys.executable, "-c", "raise SystemExit(2)", deadline=deadline)
    with pytest.raises(TimeoutError):
        await run(
            sys.executable,
            "-c",
            "import time;time.sleep(10)",
            deadline=time.monotonic() + 0.1,
        )
    work = Workspace(tmp_path, 1)
    work.create()
    source = work.input("Film.mkv")
    await run(
        "ffmpeg",
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        "color=size=128x96:duration=1",
        "-f",
        "lavfi",
        "-i",
        "anullsrc=d=1",
        "-map",
        "0",
        "-map",
        "1",
        "-map",
        "1",
        "-c:v",
        "libx264",
        "-c:a",
        "aac",
        "-metadata:s:a:0",
        "language=eng",
        "-metadata:s:a:1",
        "language=rus",
        "-metadata:s:a:1",
        "title=Official Dub | Audio: Studio Alpha",
        str(source),
        deadline=deadline,
    )
    pair = await inspect(source, Audio.OFFICIAL, deadline)
    assert pair.audio == 2 and not pair.direct
    output = await remux(work, source, pair, Audio.OFFICIAL, deadline)
    final = await inspect(output, Audio.OFFICIAL, deadline)
    assert final.direct and final.height == 96
    assert await remux(work, output, final, Audio.OFFICIAL, deadline) == output
    with pytest.raises(AudioChoiceNeeded) as needed:
        await inspect(source, Audio.FOREIGN_UNVERIFIED, deadline)
    assert [track.index for track in needed.value.tracks] == [2]
    with pytest.raises(MissingAudio):
        await inspect(source, Audio.FOREIGN_UNVERIFIED, deadline, selected_audio=1)
    manual = await inspect(source, Audio.FOREIGN_UNVERIFIED, deadline, selected_audio=2)
    assert manual.audio == 2
    expected_voice = voice_digest("named:studio alpha")
    assert expected_voice
    same = await inspect(
        source, Audio.FOREIGN_UNVERIFIED, deadline, expected_voice=expected_voice
    )
    assert same.audio == 2
    with pytest.raises(AudioChoiceNeeded):
        await inspect(
            source,
            Audio.FOREIGN_UNVERIFIED,
            deadline,
            expected_voice=voice_digest("named:studio beta"),
        )
    output.unlink()
    converted = await remux(work, source, manual, Audio.FOREIGN_UNVERIFIED, deadline)
    assert (await inspect(converted, Audio.DUB, deadline)).direct
    with (
        patch("app.media.run", AsyncMock(side_effect=InvalidMedia)),
        patch("app.media.output_at_limit", AsyncMock(return_value=True)),
        pytest.raises(OutputTooLarge),
    ):
        await remux(work, source, manual, Audio.FOREIGN_UNVERIFIED, deadline)


@pytest_asyncio.fixture
async def manager(tmp_path: Path) -> AsyncIterator[DownloadManager]:
    async with open_database(tmp_path / "db") as db:
        async with db.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        now = datetime.now(UTC)
        async with db.sessions.begin() as s:
            s.add_all(User(telegram_id=i, created_at=now) for i in [1, 2])
            s.add_all(
                Title(tmdb_id=i, media_type="movie", metadata_updated_at=now)
                for i in range(1, 10)
            )

        async def deactivate() -> None:
            await m.deactivate()

        access = AccessController(
            Telegram(bot_token=SecretStr("dummy"), owner_user_id=2, primary_user_id=1),
            deactivate,
        )
        m = DownloadManager(
            db.sessions,
            Downloads(path=tmp_path),
            access,
            AsyncMock(),
            AsyncMock(),
            AsyncMock(),
        )
        await access.activate(2)
        yield m


@pytest.mark.asyncio
async def test_admission(manager: DownloadManager) -> None:
    m = manager
    duplicates = await asyncio.gather(
        m.admit(1, 1), m.admit(1, 1), return_exceptions=True
    )
    assert sum(isinstance(x, Refused) for x in duplicates) == 1
    j = await m.claim()
    assert j and j.started_at and j.deadline_at == j.started_at + timedelta(minutes=30)
    assert not await m.claim()
    results = await asyncio.gather(
        *(m.admit(1, i) for i in range(2, 8)), return_exceptions=True
    )
    assert sum(isinstance(x, Refused) for x in results) == 1
    assert not await m.remove(1, j.id)
    assert not await m.remove(1)
    assert len(await m.waiting(1)) == 5
    assert await m.remove(1, confirmed=True)
    assert not await m.cancel(2, j.id)
    stamp = await m.cancel(1, j.id)
    assert stamp
    assert not await m.cancel(1, j.id, stamp=stamp)
    assert not await m.cancel(1, j.id, stamp=stamp, confirm=True)
    stamp = await m.cancel(1, j.id)
    assert stamp and await m.cancel(1, j.id, stamp=stamp, confirm=True) == stamp


@pytest.mark.asyncio
async def test_priority(manager: DownloadManager) -> None:
    m = manager
    uid = await m.admit(2, 1)
    assert await m.claim()
    await m.admit(2, 2)
    await m.access.deactivate(2)
    assert not await m.waiting(2)
    await m.admit(1, 2)
    assert not await m.claim()
    clean = Cleanup(m, AsyncMock(), AsyncMock())
    await clean.clear(uid)
    job = await m.claim()
    assert job and job.user_id == 1
    await m.access.activate(2)
    await m.admit(2, 1)
    for state in [
        State.FETCHING_METADATA,
        State.DOWNLOADING,
        State.VALIDATING,
        State.UPLOADING,
    ]:
        await m.transition(job.id, state)
    assert not await m.cancel(1, job.id)


@pytest.mark.asyncio
async def test_consumer(manager: DownloadManager) -> None:
    m = manager
    clean = Cleanup(m, AsyncMock(), AsyncMock())
    m.cleanup = clean.clear
    seen = []
    done = asyncio.Event()

    async def execute(job: DownloadJob) -> None:
        seen.append(job.title_id)
        if len(seen) == 2:
            done.set()
        raise AttemptFailed

    m.execute = execute
    task = asyncio.create_task(m.consume())
    try:
        await m.admit(1, 1)
        await m.admit(1, 2)
        await asyncio.wait_for(done.wait(), 5)
        assert seen == [1, 2]
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


def entry(progress: float = 0) -> Entry:
    return Entry(
        index=0,
        name="Film.mkv",
        size=500,
        progress=progress,
        priority=1,
        piece_range=(0, 1),
    )


@pytest.mark.asyncio
async def test_stall(tmp_path: Path) -> None:
    q = AsyncMock()
    q.files.return_value = [entry()]
    clock = 0.0

    async def sleep(value: float) -> None:
        nonlocal clock
        clock += value

    timer = Transfer(Downloads(), 1800, 0, 500)
    with pytest.raises(TimeoutError):
        await track(q, Owned(1, "a", tmp_path), entry(), timer, lambda: clock, sleep)
    assert clock == 120


@pytest.mark.asyncio
async def test_attempts(
    manager: DownloadManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    m = manager
    await m.admit(1, 1)
    j = await m.claim()
    assert j
    q = AsyncMock()
    q.find.return_value = None
    q.require.return_value.state = "stoppedDL"
    q.files.return_value = [entry(1)]
    q.properties.return_value = Properties(piece_size=512)
    search = AsyncMock()
    search.search.return_value = [candidate(i).release for i in [1, 1, 2, 3, 4, 5, 6]]
    clean = Cleanup(m, q, AsyncMock())
    service = Acquisition(m, q, clean, search, lambda r: candidate(r.indexerId))
    with pytest.raises(AttemptFailed):
        await service.acquire(j, Target(("Film",), 2020), "Film", False)
    assert q.add.await_count == q.remove.await_count == q.select.await_count == 5
    async with m.sessions() as s:
        saved = await s.get_one(DownloadJob, j.id)
        assert len(set(saved.tried_releases)) == saved.attempt_count == 5
    work = Workspace(m.cfg.path, 999)
    work.create()
    release = candidate(7, audio=Audio.FOREIGN_UNVERIFIED)
    release = Candidate(release.release, "Film", 2020, True, Audio.FOREIGN_UNVERIFIED)
    key = Owned(work.job, release.identity, work.source)
    q.files.return_value = [
        entry().model_copy(
            update={
                "index": 0,
                "name": "Film/S01/105 Episode.mkv",
                "size": 2_381_893_362,
            }
        ),
        entry().model_copy(
            update={
                "index": 1,
                "name": "Film/S01/104 Episode.mkv",
                "size": 1_600_000_000,
            }
        ),
        entry().model_copy(
            update={
                "index": 2,
                "name": "Film/S04/402 Episode.mkv",
                "size": 1_500_000_000,
            }
        ),
    ]
    target = Target(("Film",), 2020, 1, 5)
    with pytest.raises(TargetTooLarge) as oversized:
        await service.resolve(work, key, release, target)
    assert oversized.value.size == 2_381_893_362
    options = selectable_files(q.files.return_value, release, target)
    assert [option.entry.index for option in options if option.entry] == [1]
    work.delete()
    await m.transition(j.id, State.FAILED)
    await clean.clear(j.id)
    other_release = candidate(8, audio=Audio.FOREIGN_UNVERIFIED)
    other = Candidate(
        other_release.release, "Film", 2020, True, Audio.FOREIGN_UNVERIFIED
    )
    search.search.return_value = [release.release, other.release]
    service = Acquisition(
        m, q, clean, search, lambda r: release if r.indexerId == 7 else other
    )
    selected = f"{release.release.indexerId}:{release.identity}"
    await m.admit(1, 1, 1, 5, selected_release=selected)
    second = await m.claim()
    assert second
    with pytest.raises(ChoiceRequired) as choice:
        await service.acquire(second, target, "Film", False)
    assert choice.value.too_large == 2_381_893_362
    assert [option.candidate.identity for option in choice.value.options] == [
        other.identity
    ]
    await m.transition(second.id, State.FAILED)
    await clean.clear(second.id)
    first_base = candidate(9, audio=Audio.FOREIGN_UNVERIFIED)
    first_base.release.title = "Film (2020) | Audio: Studio Alpha"
    first = Candidate(first_base.release, "Film", 2020, True, Audio.FOREIGN_UNVERIFIED)
    next_base = candidate(10, audio=Audio.FOREIGN_UNVERIFIED)
    next_base.release.title = "Film (2020) | Audio: Studio Alpha"
    next_item = Candidate(
        next_base.release, "Film", 2020, True, Audio.FOREIGN_UNVERIFIED
    )
    wrong_base = candidate(11, audio=Audio.FOREIGN_UNVERIFIED)
    wrong_base.release.title = "Film (2020) | Audio: Studio Beta"
    wrong = Candidate(wrong_base.release, "Film", 2020, True, Audio.FOREIGN_UNVERIFIED)
    by_source = {9: first, 10: next_item, 11: wrong}
    search.search.return_value = [first.release, next_item.release, wrong.release]
    service = Acquisition(m, q, clean, search, lambda r: by_source[r.indexerId])
    q.add.reset_mock()
    q.files.side_effect = lambda owned: [
        entry().model_copy(
            update={
                "index": 0,
                "name": "Film/S01/105 Episode.mkv",
                "progress": 1.0,
                "size": 2_381_893_362 if owned.digest == first.identity else 1_000_000,
            }
        )
    ]
    picked = Selection(video=0, audio=1, height=720, direct=True, display_width=1280)
    monkeypatch.setattr(service, "inspect_audio", AsyncMock(return_value=picked))
    monkeypatch.setattr(
        "app.acquisition.remux", AsyncMock(return_value=m.cfg.path / "result.mp4")
    )
    await m.admit(1, 1, 1, 5, selected_release=f"9:{first.identity}")
    third = await m.claim()
    assert third
    result = await service.acquire(third, target, "Film", False)
    assert result.candidate.identity == next_item.identity
    assert [call.args[0].digest for call in q.add.await_args_list] == [
        first.identity,
        next_item.identity,
    ]
    await m.transition(third.id, State.FAILED)
    await clean.clear(third.id)
    q.add.reset_mock()
    q.files.side_effect = lambda owned: [
        entry().model_copy(
            update={
                "index": 0,
                "name": "Film/S01/105 Episode.mkv",
                "progress": 1.0,
                "size": 1_000_000,
            }
        )
    ]
    picked = Selection(
        video=0,
        audio=1,
        height=720,
        direct=False,
        display_width=1280,
        audio_voice="studio alpha",
    )
    inspect_mock = AsyncMock(return_value=picked)
    monkeypatch.setattr(service, "inspect_audio", inspect_mock)
    monkeypatch.setattr(
        "app.acquisition.remux",
        AsyncMock(side_effect=[OutputTooLarge(), m.cfg.path / "result.mp4"]),
    )
    await m.admit(1, 1, 1, 5, selected_release=f"9:{first.identity}")
    fourth = await m.claim()
    assert fourth
    result = await service.acquire(fourth, target, "Film", False)
    assert result.candidate.identity == next_item.identity
    assert inspect_mock.await_args_list[1].args[-1] == voice_digest(
        "named:studio alpha"
    )
    assert [call.args[0].digest for call in q.add.await_args_list] == [
        first.identity,
        next_item.identity,
    ]
    await m.transition(fourth.id, State.FAILED)
    await clean.clear(fourth.id)
    q.add.reset_mock()
    monkeypatch.setattr(
        "app.acquisition.remux", AsyncMock(return_value=m.cfg.path / "result.mp4")
    )
    await m.admit(1, 1, 1, 5, selected_release=f"9:{first.identity}")
    recovered = await m.claim()
    assert recovered
    state = SizeFallback(2_381_893_362, voice_digest("named:studio alpha"), False)
    async with m.sessions.begin() as s:
        current = await s.get_one(DownloadJob, recovered.id)
        current.error_code = state.encode()
        current.attempt_count = 1
        current.tried_releases = [first.identity]
    async with m.sessions() as s:
        recovered = await s.get_one(DownloadJob, recovered.id)
    result = await service.acquire(recovered, target, "Film", False)
    assert result.candidate.identity == next_item.identity
    assert [call.args[0].digest for call in q.add.await_args_list] == [
        next_item.identity
    ]
    await m.transition(recovered.id, State.FAILED)
    await clean.clear(recovered.id)
    q.add.reset_mock()
    search.search.return_value = [next_item.release, wrong.release]
    await m.admit(1, 1, 1, 5, selected_release=f"9:{first.identity}")
    recovered = await m.claim()
    assert recovered
    async with m.sessions.begin() as s:
        current = await s.get_one(DownloadJob, recovered.id)
        current.error_code = state.encode()
        current.attempt_count = 1
        current.tried_releases = [first.identity]
    async with m.sessions() as s:
        recovered = await s.get_one(DownloadJob, recovered.id)
    result = await service.acquire(recovered, target, "Film", False)
    assert result.candidate.identity == next_item.identity
    assert [call.args[0].digest for call in q.add.await_args_list] == [
        next_item.identity
    ]
    await m.transition(recovered.id, State.FAILED)
    await clean.clear(recovered.id)
    q.add.reset_mock()
    search.search.return_value = [first.release, next_item.release, wrong.release]
    q.files.side_effect = lambda owned: [
        entry().model_copy(
            update={
                "index": 0,
                "name": "Film/S01/105 Episode.mkv",
                "progress": 1.0,
                "size": 2_381_893_362,
            }
        )
    ]
    await m.admit(1, 1, 1, 5, selected_release=f"9:{first.identity}")
    exhausted = await m.claim()
    assert exhausted
    with pytest.raises(ChoiceRequired) as fallback_choice:
        await service.acquire(exhausted, target, "Film", False)
    assert fallback_choice.value.too_large == 2_381_893_362
    assert [option.candidate.identity for option in fallback_choice.value.options] == [
        wrong.identity
    ]
    assert [call.args[0].digest for call in q.add.await_args_list] == [
        first.identity,
        next_item.identity,
    ]


@pytest.mark.asyncio
async def test_remote(tmp_path: Path) -> None:
    key = Owned(1, "a" * 40, tmp_path)
    state = ""
    calls = []
    priority = 1

    async def handler(request: web.Request) -> web.Response:
        nonlocal state, priority
        route = request.path.split("/")[-1]
        calls.append(route)
        if route == "login":
            return web.Response(text="Ok.")
        if route == "info":
            if calls.count("info") == 1:
                raise web.HTTPUnauthorized
            return web.json_response(
                [
                    {
                        "hash": key.digest,
                        "tags": key.tag,
                        "save_path": str(tmp_path),
                        "state": state,
                    }
                ]
                if state
                else []
            )
        if route == "add":
            state = "stoppedDL"
            if request.transport:
                request.transport.close()
        if route == "files":
            return web.json_response(
                [
                    entry().model_dump(),
                    dict(entry().model_dump(), index=1, priority=priority),
                ]
            )
        if route == "properties":
            return web.json_response({"piece_size": 1024})
        if route == "filePrio" and (await request.post())["id"] == "1":
            priority = 0
        if route == "start":
            state = "downloading"
        if route == "stop":
            state = "stoppedDL"
        if route == "delete":
            state = ""
        return web.Response()

    app = web.Application()
    app.router.add_route("*", "/{path:.*}", handler)
    async with (
        TestServer(app) as server,
        ClientSession(base_url=server.make_url("/")) as session,
    ):
        q = Torrents(session, "user", SecretStr("dummy"))
        await q.add(key, "magnet:?xt=urn:btih:" + key.digest)
        assert calls.count("add") == 1 and calls.count("login") == 2
        with pytest.raises(Conflict):
            await q.remove(Owned(2, key.digest, key.source))
        assert (await q.properties(key)).piece_size == 1024
        await q.select(key, 0)
        assert priority == 0
        await q.change(key, running=True)
        await q.remove(key)
        assert not await q.find(key)


@pytest.mark.asyncio
async def test_protected_cleanup(manager: DownloadManager) -> None:
    m = manager
    q = AsyncMock()
    admin = AsyncMock()
    clean = Cleanup(m, q, admin)
    uid = await m.admit(1, 1)
    await m.claim()
    work = Workspace(m.cfg.path, uid)
    work.create()
    other = Workspace(m.cfg.path, 999)
    other.create()
    async with m.sessions.begin() as s:
        job = await s.get_one(DownloadJob, uid)
        job.workspace = str(work.path)
        job.torrent_identity = "a" * 40
    await clean.sweep()
    assert work.path.exists()
    await m.transition(uid, State.FAILED)
    q.remove.side_effect = Conflict()
    await clean.sweep()
    admin.failure.assert_awaited_once()
    assert work.path.exists()
    q.remove.side_effect = None
    await clean.sweep()
    assert not work.path.exists() and other.path.exists()
    await clean.sweep()
    assert q.remove.await_count == 2


@pytest.mark.asyncio
async def test_expiry_and_upload(manager: DownloadManager) -> None:
    m = manager
    uid = await m.admit(2, 1)
    await m.claim()
    stamp = await m.cancel(2, uid)
    assert stamp
    m.clock = lambda: stamp + timedelta(seconds=30)
    assert not await m.cancel(2, uid, stamp=stamp, confirm=True)
    again = await m.cancel(2, uid)
    for state in [
        State.FETCHING_METADATA,
        State.DOWNLOADING,
        State.VALIDATING,
        State.UPLOADING,
    ]:
        await m.transition(uid, state)
    assert not await m.cancel(2, uid, stamp=again, confirm=True)
    with pytest.raises(Refused, match="sending"):
        await m.admit(1, 1)


def test_description() -> None:
    from app.matching import File, select_file, title_matches
    from app.releases import describe

    assert title_matches(
        "Localized Name / Original Name", ("Original Name",), series=True
    )
    assert title_matches(
        "Localized Name / Original Name", ("Localized Name",), series=True
    )
    assert not title_matches(
        "Localized Name: Spin Off", ("Original Name",), series=True
    )
    target = Target(("Localized Name", "Original Name"), 2020, 1, 3)
    episode = File("Season_01/03. Episode.mkv", 500000)
    assert (
        select_file(target, "Localized Name / Original Name", "series", 2020, [episode])
        == episode
    )
    assert not select_file(
        target,
        "Localized Name / Original Name",
        "series",
        2020,
        [File("Season_01/03-04.mkv", 500000)],
    )
    assert not select_file(
        target,
        "Localized Name / Original Name",
        "series",
        2020,
        [File("Season_02/03. Episode.mkv", 500000)],
    )
    large = File("Original Name/S01/103 Episode.mkv", 2_381_893_362)
    assert not select_file(
        target, "Localized Name / Original Name", "series", 2020, [large]
    )
    assert (
        select_file(
            target,
            "Localized Name / Original Name",
            "series",
            2020,
            [large],
            size_limit=None,
        )
        == large
    )
    second_style = File("Original Name/1 Сезон/03. Episode.mkv", 1_142_000_000)
    assert (
        select_file(
            target, "Localized Name / Original Name", "series", 2020, [second_style]
        )
        == second_style
    )
    r = candidate(1).release
    assert describe(r, False) is None
    r.title = "Film (2020) Official Dub 720p"
    unverified = describe(r, False)
    assert unverified and unverified.audio == Audio.FOREIGN_UNVERIFIED
    assert not rank([unverified], Target(("Film",), 2020), False)
    assert rank(
        [unverified], Target(("Film",), 2020), False, allow_unverified_audio=True
    )
    r.title += " RUS"
    c = describe(r, False)
    assert c and c.audio == Audio.OFFICIAL and c.resolution == 720


@pytest.mark.asyncio
async def test_consecutive_episodes(manager: DownloadManager) -> None:
    m = manager
    q = AsyncMock()
    q.find.return_value = None
    q.require.return_value.state = "stoppedDL"
    q.properties.return_value = Properties(piece_size=512)
    search = AsyncMock()
    release = candidate(1).release
    release.title = "Film (2020) S01 RUS Official Dub"
    search.search.return_value = [release]
    clean = Cleanup(m, q, AsyncMock())
    service = Acquisition(m, q, clean, search)
    events = []

    async def add(key: Owned, magnet: str) -> None:
        events.append(("add", key.digest))

    async def remove(key: Owned) -> None:
        events.append(("remove", key.digest))

    async def change(key: Owned, *, running: bool) -> None:
        if running:
            await run(
                "ffmpeg",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "color=size=128x96:duration=1",
                "-f",
                "lavfi",
                "-i",
                "anullsrc=d=1",
                "-c:v",
                "libx264",
                "-c:a",
                "aac",
                "-movflags",
                "+faststart",
                str(key.source / f"S01E0{number}.mp4"),
                deadline=time.monotonic() + 10,
            )

    q.change.side_effect = change
    q.add.side_effect = add
    q.remove.side_effect = remove
    for number in [1, 2]:
        uid = await m.admit(1, 1, 1, number)
        j = await m.claim()
        assert j
        q.files.return_value = [
            entry(1).model_copy(update={"name": f"S01E0{i}.mp4", "index": i - 1})
            for i in [1, 2]
        ]
        result = await service.acquire(
            j, Target(("Film",), 2020, 1, number), "Film", False
        )
        assert result.path.is_file()
        assert q.select.await_args.args[1] == number - 1
        await m.transition(uid, State.UPLOADING)
        await m.transition(uid, State.COMPLETED)
        await clean.clear(uid)
        assert not result.path.exists()
    assert events == [("add", release.infoHash), ("remove", release.infoHash)] * 2


def test_original_pack_without_audio_labels() -> None:
    from app.releases import describe

    r = candidate(1).release
    r.title = "Интерны [S01-14 + Фильм о фильме] (2010-2016) DVDRip, HDTV, WEB-DL"  # noqa: RUF001
    item = describe(r, True)
    assert item is not None
    target = Target(("Интерны",), 2010, 1, 1)
    assert rank([item], target, True) == [item]
    assert not rank([item], Target(("Интерны",), 2010, 15, 1), True)
    foreign = describe(r, False)
    assert foreign and foreign.audio == Audio.FOREIGN_UNVERIFIED
    assert not rank([foreign], target, False)
    track = Stream(index=1, codec_type="audio", codec_name="aac")
    assert eligible(track, 1, item.audio)
    assert not eligible(track, 2, item.audio)
    track.tags = {"language": "rus"}
    assert eligible(track, 1, item.audio)
    track.tags = {"language": "rus", "title": "Дубляж"}
    assert not eligible(track, 1, item.audio)
    r.title = "Интерны / S1E2 of 20 (2010) WEB-DL-AVC"
    second = describe(r, True)
    assert second and not rank([second], target, True)
    r.title = "Интерны (2010) S01E01 WEB-DL-AVC"
    first = describe(r, True)
    assert first and rank([first], target, True)


@pytest.mark.asyncio
async def test_irrelevant_results_do_not_imply_missing_dub(
    manager: DownloadManager,
) -> None:
    await manager.admit(1, 1)
    job = await manager.claim()
    assert job
    q = AsyncMock()
    search = AsyncMock()
    release = candidate(1).release
    release.title = "Film [S02E01] (2020)"
    search.search.return_value = [release]
    service = Acquisition(manager, q, Cleanup(manager, q, AsyncMock()), search)
    for russian in (True, False):
        with pytest.raises(AttemptFailed, match=r"^unmatched$"):
            await service.acquire(job, Target(("Film",), 2020, 1, 1), "Film", russian)
    q.add.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "body", "success"),
    [(204, "", True), (200, "Ok.", True), (200, "Fails.", False)],
)
async def test_qbittorrent_login_responses(
    status: int, body: str, success: bool
) -> None:
    async def login(request: web.Request) -> web.Response:
        return web.Response(status=status, text=body)

    app = web.Application()
    app.router.add_post("/api/v2/auth/login", login)
    async with (
        TestServer(app) as server,
        ClientSession(base_url=server.make_url("/")) as session,
    ):
        torrents = Torrents(session, "user", SecretStr("password"))
        if success:
            await torrents.login()
            assert torrents.ready
        else:
            with pytest.raises(PermissionError):
                await torrents.login()
            assert not torrents.ready
