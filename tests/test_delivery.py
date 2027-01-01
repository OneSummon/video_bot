import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
import pytest_asyncio
from aiogram.exceptions import TelegramBadRequest, TelegramRetryAfter
from aiogram.methods import SendVideo
from aiogram.types import Message, Video
from pydantic import SecretStr
from sqlalchemy import select

from app.access import AccessController
from app.acquisition import Cleanup
from app.config.settings import Database, Downloads, Telegram
from app.database import open_database
from app.delivery import Control, Delivery, Media, expired
from app.interaction import AudioTrackChoice, Interaction
from app.job_states import JobStatus as State
from app.manager import AttemptFailed, DownloadManager, Refused
from app.media import Stream
from app.migrate import upgrade
from app.models import DownloadJob as Job
from app.models import History, Title, User, VideoCache
from app.navigation import RequestVideo
from app.runner import Runner
from app.tmdb import Episode, Season, SeasonDetails, Series
from app.workspace import Workspace

MEDIA = Media(
    source=5, audio="Дубляж", resolution="720p", size=5000000, width=1280, height=720
)
VIDEO = Video(
    file_id="file", file_unique_id="unique", duration=1, width=1280, height=720
)


@pytest_asyncio.fixture
async def ui(tmp_path: Path) -> AsyncIterator[Interaction]:
    settings = Database(path=tmp_path / "test.sqlite", backup_path=tmp_path / "backups")
    await upgrade(settings)
    await upgrade(settings)
    assert not list(settings.backup_path.glob("*"))
    async with open_database(settings.path) as db:
        now = datetime.now(UTC)
        async with db.sessions.begin() as s:
            s.add(User(telegram_id=1, created_at=now))
            for i in range(1, 5):
                s.add(
                    Title(
                        tmdb_id=i,
                        media_type="series" if i == 3 else "movie",
                        localized_title=f"Test{i}",
                        release_year=2020,
                        metadata_updated_at=now,
                    )
                )
        access = AccessController(
            Telegram(bot_token=SecretStr("dummy"), owner_user_id=2, primary_user_id=1),
            AsyncMock(),
        )
        m = DownloadManager(
            db.sessions,
            Downloads(path=tmp_path),
            access,
            AsyncMock(),
            AsyncMock(),
            AsyncMock(),
        )
        d = Delivery(
            AsyncMock(),
            m,
            Cleanup(m, AsyncMock(), AsyncMock()),
            AsyncMock(),
            AsyncMock(),
        )
        yield Interaction(d, AsyncMock())


async def upload(ui: Interaction) -> tuple[Job, Title]:
    uid = await ui.m.admit(1, 1)
    await ui.m.claim()
    for state in [
        State.FETCHING_METADATA,
        State.DOWNLOADING,
        State.VALIDATING,
        State.UPLOADING,
    ]:
        await ui.m.transition(uid, state)
    async with ui.m.sessions() as s:
        return await s.get_one(Job, uid), await s.get_one(Title, 1)


@pytest.mark.asyncio
async def test_send_cache_and_invalidation(ui: Interaction) -> None:
    j, t = await upload(ui)
    bot = ui.bot
    assert isinstance(bot, AsyncMock)
    retry = TelegramRetryAfter(
        method=SendVideo(chat_id=1, video="x"), message="retry", retry_after=1
    )
    bot.send_video.side_effect = [retry, retry, retry, SimpleNamespace(video=VIDEO)]
    await ui.d.deliver(j, t, MEDIA, "file:///data/downloads/test.mp4")
    assert isinstance(ui.d.sleep, AsyncMock)
    assert [c.args[0] for c in ui.d.sleep.await_args_list] == [5, 15, 30]
    async with ui.m.sessions() as s:
        assert (await s.get_one(Job, j.id)).status == State.COMPLETED
        assert await s.scalar(select(History.id))
        assert await s.scalar(select(VideoCache.file_id)) == "file"
    bot.send_video.side_effect = None
    bot.send_video.return_value.video = VIDEO
    r = RequestVideo(title=1)
    assert not await ui.d.reuse(1, t, r, {6})
    assert await ui.d.reuse(1, t, r, {5})
    assert bot.send_video.await_args.args[1] == "file"
    await ui.d.invalidate({5, 6})
    bot.send_video.side_effect = TelegramBadRequest(
        method=SendVideo(chat_id=1, video="file"), message="wrong file identifier"
    )
    assert not await ui.d.reuse(1, t, r, {5})
    async with ui.m.sessions() as s:
        assert not await s.scalar(select(VideoCache.file_id))
        assert await s.scalar(select(History.id))


@pytest.mark.asyncio
async def test_lost_reply_and_late_receipt(ui: Interaction) -> None:
    j, t = await upload(ui)
    w = Workspace(ui.m.cfg.path, j.id)
    w.create()
    async with ui.m.sessions.begin() as s:
        current = await s.get_one(Job, j.id)
        current.workspace = str(w.path)
    bot = ui.bot
    assert isinstance(bot, AsyncMock)
    bot.send_video.side_effect = TimeoutError
    now = ui.m.clock()
    ui.m.clock = lambda: now
    await ui.d.deliver(j, t, MEDIA, "file:///video")
    now += timedelta(minutes=55)
    await ui.d.check()
    assert w.path.exists()
    now += timedelta(minutes=5)
    await ui.d.check()
    assert not w.path.exists()
    now += timedelta(minutes=3)
    await ui.handle(1, Control(action="received", job=j.id))
    async with ui.m.sessions() as s:
        assert await s.scalar(select(History.id))
        assert not await s.scalar(select(VideoCache.id))
        assert (await s.get_one(Job, j.id)).status == State.COMPLETED
    bot.send_video.assert_awaited_once()


@pytest.mark.asyncio
async def test_navigation_and_controls(ui: Interaction) -> None:
    await ui.enqueue(1, RequestVideo(title=1))
    j = await ui.m.claim()
    assert j
    second = await ui.m.admit(1, 2)
    async with ui.m.sessions() as s:
        t = await s.get_one(Title, 1)
    text, rows = await ui.progress(j, t)
    assert "Test2" in text and len(rows) == 3
    with pytest.raises(Refused):
        await ui.handle(2, Control(action="remove", job=second))
    await ui.handle(1, Control(action="queue", job=j.id))
    _, rows = await ui.progress(j, t)
    await ui.handle(1, Control.unpack(rows[0][0].callback_data or ""))
    assert not await ui.m.waiting(1)
    await ui.m.admit(1, 2)
    await ui.handle(1, Control(action="clear", job=j.id))
    _, rows = await ui.progress(j, t)
    await ui.handle(1, Control.unpack(rows[0][0].callback_data or ""))
    assert not await ui.m.waiting(1)
    await ui.handle(1, Control(action="cancel", job=j.id))
    async with ui.m.sessions() as s:
        live = await s.get_one(Job, j.id)
    _, rows = await ui.progress(live, t)
    await ui.handle(1, Control.unpack(rows[0][0].callback_data or ""))
    async with ui.m.sessions() as s:
        assert (await s.get_one(Job, j.id)).status == State.CANCELLED


@pytest.mark.asyncio
async def test_series_actions(ui: Interaction) -> None:
    api = ui.d.api
    assert isinstance(api, AsyncMock)
    api.episode.return_value = Episode(
        episode_number=1, air_date=datetime.now(UTC).date()
    )
    api.title.return_value = Series(
        id=3,
        name="show",
        seasons=[Season(season_number=i, episode_count=1) for i in [1, 2]],
    )
    api.season.return_value = SeasonDetails(
        season_number=2, episodes=[api.episode.return_value]
    )
    await ui.enqueue(1, RequestVideo(title=3, season=1, episode=1))
    j = await ui.m.claim()
    assert j
    async with ui.m.sessions() as s:
        t = await s.get_one(Title, 3)
    rows = await ui.d.actions(j, t)
    assert RequestVideo.unpack(rows[0][0].callback_data or "").season == 2
    await ui.report(j, t, "format")
    api.episode.return_value = Episode(episode_number=2)
    with pytest.raises(Refused):
        await ui.enqueue(1, RequestVideo(title=3, season=1, episode=2))


@pytest.mark.asyncio
async def test_recover_and_expire(ui: Interaction) -> None:
    j, t = await upload(ui)
    runner = Runner(ui, AsyncMock())
    assert await runner.recover() is None
    async with ui.m.sessions() as s:
        live = await s.get_one(Job, j.id)
        assert live.status == State.DELIVERY_UNKNOWN
        assert live.unknown_at
        assert expired(live, live.unknown_at + timedelta(hours=1), 3600, 600)
    future = ui.m.clock() + timedelta(days=3)
    ui.m.clock = lambda: future
    await runner.purge()
    async with ui.m.sessions() as s:
        assert await s.get(Job, j.id)
    with pytest.raises(AttemptFailed):
        await ui.d.send(j, t, MEDIA, "file:///path")
    await ui.d.finish(j.id)
    await runner.purge()
    async with ui.m.sessions() as s:
        assert not await s.get(Job, j.id)


@pytest.mark.asyncio
async def test_job_runner(ui: Interaction) -> None:
    from app.acquisition import Prepared
    from app.prowlarr import Release
    from app.releases import Audio, Candidate
    from app.tmdb import Movie

    api = ui.d.api
    bot = ui.bot
    assert isinstance(api, AsyncMock) and isinstance(bot, AsyncMock)
    bot.send_message.return_value.message_id = 101
    bot.send_video.return_value.video = VIDEO
    api.title.return_value = Movie(id=1, title="Test1", original_language="ru")
    a = AsyncMock()
    runner = Runner(ui, a)
    assert isinstance(ui.search, AsyncMock)
    ui.search.enabled.return_value = {1}

    async def acquire(j: Job, *args: object) -> Prepared:
        w = Workspace(ui.m.cfg.path, j.id)
        w.create()
        w.output.write_bytes(b"fixture")
        for status in (State.FETCHING_METADATA, State.DOWNLOADING, State.VALIDATING):
            await ui.m.transition(j.id, status)
        release = Release(indexerId=1, title="Test1", guid="fake", protocol="torrent")
        return Prepared(
            w.output, Candidate(release, "Test1", 2020, False, Audio.ORIGINAL), 720
        )

    a.acquire.side_effect = acquire
    for i in [1, 2]:
        uid = await ui.m.admit(1, i)
        j = await ui.m.claim()
        assert j
        if i == 2:
            a.acquire.side_effect = AttemptFailed("format")
        await runner.run(j)
        async with ui.m.sessions() as s:
            current = await s.get_one(Job, uid)
            assert current.status == (State.COMPLETED if i == 1 else State.FAILED)
    bot.send_video.assert_awaited_once()
    assert bot.send_video.await_args_list[0].args[1].startswith("file://")


@pytest.mark.asyncio
async def test_runtime_lifetime(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio
    import signal
    from collections.abc import Callable
    from contextlib import asynccontextmanager

    from aiogram import Bot
    from fakeredis.aioredis import FakeRedis

    from app import bootstrap, runtime
    from app.config import Settings
    from app.config.settings import Integrations, Redis
    from app.redis_client import RedisClient
    from app.telegram_client import TelegramPolling

    settings = Settings(
        telegram=Telegram(
            bot_token=SecretStr("123456:dummy"), owner_user_id=2, primary_user_id=1
        ),
        database=Database(
            path=tmp_path / "test.sqlite", backup_path=tmp_path / "backups"
        ),
        redis=Redis(password=SecretStr("dummy")),
        integrations=Integrations(
            tmdb_api_key=SecretStr("dummy"),
            prowlarr_api_key=SecretStr("dummy"),
            qbittorrent_username="test",
            qbittorrent_password=SecretStr("dummy"),
        ),
        downloads=Downloads(path=tmp_path),
    )
    bot = AsyncMock(spec=Bot)

    @asynccontextmanager
    async def telegram(*args: object) -> AsyncIterator[Bot]:
        yield bot

    @asynccontextmanager
    async def redis(*args: object, **kwargs: object) -> AsyncIterator[RedisClient]:
        async with FakeRedis() as raw:
            yield RedisClient(raw)

    callbacks: dict[int, Callable[[], None]] = {}
    loop = asyncio.get_running_loop()
    monkeypatch.setattr(
        loop, "add_signal_handler", lambda sig, cb: callbacks.update({sig: cb})
    )
    monkeypatch.setattr(loop, "remove_signal_handler", lambda sig: callbacks.pop(sig))

    async def poll(self: TelegramPolling) -> None:
        assert (tmp_path / "test.sqlite").exists()
        callbacks[signal.SIGTERM]()
        await asyncio.Event().wait()

    monkeypatch.setattr(runtime, "open_telegram", telegram)
    monkeypatch.setattr(runtime, "open_redis", redis)
    monkeypatch.setattr(TelegramPolling, "run", poll)
    await asyncio.wait_for(bootstrap.run(settings), 5)
    assert not callbacks
    assert bot.send_message.await_count == 2
    assert (tmp_path / ".heartbeat").exists()


@pytest.mark.asyncio
async def test_migration_guard(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio
    import sqlite3
    from contextlib import closing

    from alembic.config import Config

    from alembic import command
    from app import migrate

    settings = Database(path=tmp_path / "old.sqlite", backup_path=tmp_path / "backup")
    config = Config("alembic.ini")
    config.attributes["database_path"] = settings.path
    await asyncio.to_thread(command.upgrade, config, "0001_users_titles")

    def revision(path: Path) -> str:
        with closing(sqlite3.connect(path)) as db:
            return str(
                db.execute("SELECT version_num FROM alembic_version").fetchone()[0]
            )

    with monkeypatch.context() as patch:
        patch.setattr(migrate, "create_backup", AsyncMock(side_effect=OSError))
        with pytest.raises(OSError):
            await upgrade(settings)
    assert await asyncio.to_thread(revision, settings.path) == "0001_users_titles"
    await upgrade(settings)
    await upgrade(settings)
    backups = list(settings.backup_path.glob("migration_*.sqlite3"))
    assert len(backups) == 1
    assert await asyncio.to_thread(revision, backups[0]) == "0001_users_titles"
    assert await asyncio.to_thread(revision, settings.path) == "0007_selected_release"


@pytest.mark.asyncio
async def test_retained_resend(ui: Interaction) -> None:
    j, _ = await upload(ui)
    w = Workspace(ui.m.cfg.path, j.id)
    w.create()
    w.output.write_bytes(b"fixture")
    (w.path / "delivery.json").write_text(MEDIA.model_dump_json())
    async with ui.m.sessions.begin() as s:
        live = await s.get_one(Job, j.id)
        live.output_path = str(w.output)
        live.workspace = str(w.path)
    await ui.d.uncertain(j.id)
    assert isinstance(ui.bot, AsyncMock) and isinstance(ui.search, AsyncMock)
    ui.bot.send_video.return_value.video = VIDEO
    ui.search.enabled.return_value = {5}
    await ui.handle(1, Control(action="resend", job=j.id))
    assert ui.bot.send_video.await_args_list[0].args[1] == w.output.as_uri()
    assert not w.path.exists()
    with pytest.raises(Refused):
        await ui.handle(1, Control(action="resend", job=j.id))
    ui.bot.send_video.assert_awaited_once()


@pytest.mark.asyncio
async def test_failed_commit_rolls_back(
    ui: Interaction, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sqlalchemy.exc import OperationalError

    from app.repositories import VideoCacheRepository

    j, t = await upload(ui)
    assert isinstance(ui.bot, AsyncMock)
    ui.bot.send_video.return_value.video = VIDEO
    monkeypatch.setattr(
        VideoCacheRepository,
        "put",
        AsyncMock(side_effect=OperationalError("insert", {}, RuntimeError())),
    )
    await ui.d.deliver(j, t, MEDIA, "file:///sample")
    async with ui.m.sessions() as s:
        assert (await s.get_one(Job, j.id)).status == State.DELIVERY_UNKNOWN
        assert not await s.scalar(select(History.id))
        assert not await s.scalar(select(VideoCache.id))
    ui.bot.send_video.assert_awaited_once()


@pytest.mark.asyncio
async def test_progress_and_stale_controls(ui: Interaction) -> None:
    from app.torrents import Entry

    uid = await ui.m.admit(1, 1)
    await ui.m.claim()
    await ui.m.transition(uid, State.FETCHING_METADATA)
    await ui.m.transition(uid, State.DOWNLOADING)
    w = Workspace(ui.m.cfg.path, uid)
    w.create()
    (w.path / "edition").write_text("1 official 720")
    async with ui.m.sessions.begin() as s:
        j = await s.get_one(Job, uid)
        t = await s.get_one(Title, 1)
        j.source_path = str(w.source / "target")
        j.torrent_identity = "a" * 40
    q = ui.d.clean.q
    assert isinstance(q, AsyncMock)
    q.files.return_value = [
        Entry(
            index=0,
            name="target",
            size=5000000,
            progress=0.6,
            priority=1,
            piece_range=(0, 1),
        )
    ]
    text, rows = await ui.progress(j, t)
    assert "720p" in text and "60%" in text
    cancel = Control.unpack(rows[0][0].callback_data or "")
    await ui.m.transition(uid, State.VALIDATING)
    assert isinstance(ui.bot, AsyncMock)
    ui.bot.send_message.return_value.message_id = 555
    tracks = [
        Stream(
            index=2,
            codec_type="audio",
            codec_name="aac",
            tags={"language": "rus", "title": "Dub"},
        )
    ]
    selection = asyncio.create_task(
        ui.choose_audio(uid, 1, tracks, asyncio.get_running_loop().time() + 5)
    )
    await asyncio.sleep(0)
    callback = MagicMock()
    callback.from_user.id = 1
    callback.answer = AsyncMock()
    message = MagicMock(spec=Message)
    message.chat = SimpleNamespace(id=1)
    message.message_id = 555
    data = AudioTrackChoice(job=uid, index=2)
    callback.data = data.pack()
    message.reply_markup = SimpleNamespace(
        inline_keyboard=[[SimpleNamespace(callback_data=callback.data)]]
    )
    callback.message = message
    handler = ui.router().callback_query.handlers[0].callback
    await handler(callback, data)
    assert await selection == 2
    assert uid not in ui.audio_choices
    ui.bot.edit_message_reply_markup.assert_awaited()
    with pytest.raises(AttemptFailed, match="audio_timeout"):
        await ui.choose_audio(uid, 1, tracks, asyncio.get_running_loop().time() - 1)
    with pytest.raises(AttemptFailed, match="audio"):
        await ui.choose_audio(uid, 1, [], asyncio.get_running_loop().time() + 5)
    from app.acquisition import ChoiceOption
    from app.prowlarr import Release
    from app.releases import Audio, Candidate

    release = Release(
        indexerId=1, title="Film 1080p", guid="x", protocol="torrent", seeders=5
    )
    candidate = Candidate(release, "Film", 2020, True, Audio.FOREIGN_UNVERIFIED)
    file = Entry(
        index=0,
        name="Film/S01/103 Episode.mkv",
        size=1_600_000_000,
        progress=0,
        priority=0,
        piece_range=(0, 1),
    )
    options = [ChoiceOption(candidate, file)]
    rows = ui.choice_rows(j, t, options, 0)
    assert "Сезон 1 · серия 3" in rows[0][0].text
    text = ui.choice_text(
        [ChoiceOption(candidate)], 0, files=False, audio=True, too_large=2_381_893_362
    )
    assert "2382" in text and "2000" in text and "\n\n" in text
    audio_prompt = ui.bot.send_message.await_args.args[1]
    assert "\n\n" in audio_prompt
    assert (
        "Дорожка 2" in audio_prompt
        and "Язык:" in audio_prompt
        and "Название:" in audio_prompt
    )
    capped = ui.choice_text(
        [ChoiceOption(candidate)], 0, files=False, audio=True, too_large=2_000_000_000
    )
    assert "2000" in capped and "2382" not in capped
    await ui.m.transition(uid, State.UPLOADING)
    with pytest.raises(Refused):
        await ui.handle(1, cancel)
    async with ui.m.sessions() as s:
        live = await s.get_one(Job, uid)
    text, rows = await ui.progress(live, t)
    assert "100%" in text and not rows
