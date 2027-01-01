"""Inspect streams and prepare a playable MP4."""

import asyncio
import re
import shutil
import struct
from contextlib import suppress
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

from pydantic import BaseModel, Field

from app.releases import Audio, classify, track_attribution, voice_digest
from app.workspace import Workspace


class MissingAudio(ValueError):
    """No eligible Russian track was identified."""


class InvalidMedia(ValueError):
    """An incompatible or unreadable release."""


class OutputTooLarge(InvalidMedia):
    """Preparation reached the output size limit."""

    def __init__(self) -> None:
        super().__init__("output size limit")
        self.voice: str | None = None
        self.user_selected = False


async def run(*args: str, deadline: float) -> bytes:
    async with asyncio.timeout_at(deadline):
        proc = await asyncio.create_subprocess_exec(
            *args,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            if not proc.stdout:
                raise InvalidMedia
            data = bytearray()
            while part := await proc.stdout.read(65536):
                data.extend(part)
                if len(data) > 4_000_000:
                    raise InvalidMedia
            if await proc.wait():
                raise InvalidMedia
            return bytes(data)
        finally:
            if proc.returncode is None:
                with suppress(ProcessLookupError):
                    proc.kill()
                await proc.communicate()


class Stream(BaseModel):
    index: int
    codec_type: str
    codec_name: str = ""
    height: int = 0
    width: int = 0
    sample_aspect_ratio: str | None = None
    tags: dict[str, str] = Field(default_factory=dict)
    disposition: dict[str, int] = Field(default_factory=dict)


class AudioChoiceNeeded(Exception):
    """The requester must identify a full Russian dub."""

    def __init__(self, tracks: list[Stream]) -> None:
        self.tracks = tracks


def user_selectable_audio(stream: Stream) -> bool:
    tags = {k.lower(): v.casefold() for k, v in stream.tags.items()}
    language = tags.get("language", "und")
    title = tags.get("title", "")
    return (
        stream.index >= 0
        and not stream.disposition.get("comment", 0)
        and not stream.disposition.get("visual_impaired", 0)
        and bool(stream.codec_name)
        and language in {"ru", "rus", "und", ""}
        and not re.search(
            r"voice[ -]?over|закадр|многоголос|двухголос|одноголос|"
            r"коммент|commentary|english|англий|original|оригинал|"
            r"\b(mvo|dvo|avo|vo)\b",
            title,
        )
    )


class Format(BaseModel):
    format_name: str
    size: int
    duration: float = 0


class Probe(BaseModel):
    streams: list[Stream]
    format: Format


@dataclass(frozen=True)
class Selection:
    video: int
    audio: int
    height: int
    direct: bool
    video_codec: str = "h264"
    audio_codec: str = "aac"
    duration: float = 0
    assumed_language: bool = False
    display_width: int = 0
    audio_voice: str | None = None


def faststart(path: Path) -> bool:
    with path.open("rb") as f:
        while len(header := f.read(8)) == 8:
            size, kind = struct.unpack(">I4s", header)
            if kind == b"moov":
                return True
            if kind == b"mdat" or size < 8:
                return False
            f.seek(size - 8, 1)
    return False


def eligible(stream: Stream, count: int, audio: Audio) -> bool:
    tags = {k.lower(): v.casefold() for k, v in stream.tags.items()}
    lang = tags.get("language", "und")
    title = tags.get("title", "")
    if not stream.codec_name or lang not in {"ru", "rus", "und", ""}:
        return False
    if audio == Audio.UNVERIFIED:
        if (lang in {"und", ""} and count != 1) or re.search(r"дубл|dub", title):
            return False
        audio = Audio.ORIGINAL
    if lang in {"und", ""} and count > 1:
        return False
    if any(
        v in title
        for v in (
            "english",
            "англий",
            "voice",
            "закадр",
            "mvo",
            "dvo",
            "avo",
            "коммент",
            "commentary",
            "голос",
        )
    ):
        return False
    evidence = classify(title, audio == Audio.ORIGINAL)
    if evidence:
        return evidence == audio or (
            audio == Audio.OFFICIAL
            and evidence == Audio.DUB
            and "неофициаль" not in title
        )
    return count == 1 and not any(
        v in title for v in ("оригинал", "original", "дуб", "dub")
    )


async def inspect(
    path: Path,
    audio: Audio,
    deadline: float,
    *,
    selected_audio: int | None = None,
    expected_voice: str | None = None,
) -> Selection:
    raw = await run(
        "ffprobe",
        "-v",
        "error",
        "-show_format",
        "-show_streams",
        "-of",
        "json",
        str(path),
        deadline=deadline,
    )
    probe = Probe.model_validate_json(raw)
    mp4 = path.suffix.lower() == ".mp4" and "mp4" in probe.format.format_name.split(",")
    mkv = (
        path.suffix.lower() == ".mkv"
        and "matroska" in probe.format.format_name.split(",")
    )
    avi = path.suffix.lower() == ".avi" and "avi" in probe.format.format_name.split(",")
    if not (mp4 or mkv or avi) or not 0 < probe.format.size <= 2_000_000_000:
        raise InvalidMedia
    videos = [
        s
        for s in probe.streams
        if s.codec_type == "video" and not s.disposition.get("attached_pic")
    ]
    tracks = [s for s in probe.streams if s.codec_type == "audio"]
    if len(videos) != 1 or min(videos[0].width, videos[0].height) <= 0:
        raise InvalidMedia
    if audio == Audio.FOREIGN_UNVERIFIED:
        choices = [s for s in tracks if user_selectable_audio(s)]
        if not choices:
            raise MissingAudio
        if selected_audio is None and expected_voice:
            matching = [
                track
                for track in choices
                if (
                    attribution := track_attribution(
                        {k.lower(): v for k, v in track.tags.items()}.get("title", "")
                    )
                )
                and voice_digest("named:" + attribution) == expected_voice
            ]
            if len(matching) == 1:
                selected_audio = matching[0].index
        if selected_audio is None:
            raise AudioChoiceNeeded(choices[:64])
        selected = next((s for s in choices if s.index == selected_audio), None)
        if selected is None:
            raise MissingAudio
    else:
        choices = [s for s in tracks if eligible(s, len(tracks), audio)]
        if not choices:
            raise MissingAudio
        selected = max(choices, key=lambda s: s.disposition.get("default", 0))
    direct = (
        mp4
        and videos[0].codec_name == "h264"
        and selected.codec_name == "aac"
        and len(probe.streams) == 2
        and await asyncio.to_thread(faststart, path)
    )
    ratio = videos[0].sample_aspect_ratio or "1:1"
    try:
        numerator, denominator = map(int, ratio.split(":"))
        aspect = Fraction(numerator, denominator)
        if aspect <= 0 or aspect > 16 or aspect < Fraction(1, 16):
            aspect = Fraction(1)
    except ValueError, ZeroDivisionError:
        aspect = Fraction(1)
    display_width = max(1, round(videos[0].width * aspect))
    return Selection(
        videos[0].index,
        selected.index,
        videos[0].height,
        direct,
        videos[0].codec_name,
        selected.codec_name,
        probe.format.duration,
        audio in {Audio.UNVERIFIED, Audio.FOREIGN_UNVERIFIED}
        and {k.lower(): v.casefold() for k, v in selected.tags.items()}.get(
            "language", "und"
        )
        in {"und", ""},
        display_width,
        track_attribution(
            {k.lower(): v for k, v in selected.tags.items()}.get("title", "")
        ),
    )


async def output_at_limit(path: Path) -> bool:
    try:
        return (await asyncio.to_thread(path.stat)).st_size >= 1_990_000_000
    except FileNotFoundError:
        return False


async def remux(
    work: Workspace, path: Path, pair: Selection, audio: Audio, deadline: float
) -> Path:
    await asyncio.to_thread(work.check, work.output)
    await asyncio.to_thread(work.check, path)
    if pair.direct:
        return path
    transcode = pair.video_codec != "h264" or pair.audio_codec != "aac"
    if transcode and pair.duration <= 0:
        raise InvalidMedia
    free = await asyncio.to_thread(lambda: shutil.disk_usage(work.root).free)
    if free < 3_000_000_000:
        raise ValueError("insufficient space")
    try:
        await run(
            "ffmpeg",
            "-v",
            "error",
            "-nostdin",
            "-n",
            "-i",
            str(path),
            "-map",
            f"0:{pair.video}",
            "-map",
            f"0:{pair.audio}",
            "-c:v",
            "libx264" if pair.video_codec != "h264" else "copy",
            *(
                []
                if pair.video_codec == "h264"
                else [
                    "-preset",
                    "veryfast",
                    "-crf",
                    "18",
                    "-threads",
                    "1",
                    "-pix_fmt",
                    "yuv420p",
                ]
            ),
            "-c:a",
            "aac" if pair.audio_codec != "aac" else "copy",
            "-fs",
            "1999000000",
            "-map_metadata",
            "-1",
            "-map_chapters",
            "-1",
            "-metadata:s:a:0",
            "language=und" if pair.assumed_language else "language=rus",
            "-movflags",
            "+faststart",
            str(work.output),
            deadline=deadline,
        )
    except InvalidMedia as error:
        if await output_at_limit(work.output):
            raise OutputTooLarge from error
        raise
    try:
        result = await inspect(
            work.output,
            Audio.DUB if audio == Audio.FOREIGN_UNVERIFIED else audio,
            deadline,
        )
    except ValueError as error:
        if await output_at_limit(work.output):
            raise OutputTooLarge from error
        raise
    if (
        not result.direct
        or result.height != pair.height
        or (
            pair.duration > 0
            and result.duration < pair.duration - max(2, pair.duration * 0.01)
        )
    ):
        if await output_at_limit(work.output):
            raise OutputTooLarge
        raise InvalidMedia
    return work.output
