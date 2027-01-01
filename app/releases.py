"""Evidence supplied by a verified release description."""

import hashlib
import re
from dataclasses import dataclass
from enum import StrEnum

from app.matching import Target
from app.prowlarr import Release


class Audio(StrEnum):
    UNVERIFIED = "unverified"
    FOREIGN_UNVERIFIED = "foreign_unverified"
    ORIGINAL = "original"
    OFFICIAL = "official"
    DUB = "dub"


def classify(label: str, russian_original: bool) -> Audio | None:
    text = label.casefold()
    if re.search(
        r"voice[ -]?over|закадр|многоголос|двухголос|одноголос|"
        r"\b(mvo|dvo|avo|vo|commentary)\b|комментар|неполный",
        text,
    ):
        return None
    original = bool(re.search(r"оригинал|original", text))
    dub = bool(re.search(r"дубляж|дублирован|full dub|dubbed|\bdub\b", text))
    if original == dub or original != russian_original:
        return None
    if original:
        return Audio.ORIGINAL
    return (
        Audio.OFFICIAL if re.search(r"\b(официальн\w*|official)\b", text) else Audio.DUB
    )


@dataclass(frozen=True)
class Candidate:
    release: Release
    name: str
    year: int
    series: bool
    audio: Audio
    resolution: int | None = None
    verified: bool = False
    compatible: bool = True
    seasons: tuple[int, int] | None = None
    episodes: tuple[int, int] | None = None

    @property
    def identity(self) -> str:
        return (self.release.infoHash or "").lower()


def voice_attribution(label: str) -> str | None:
    """Identify one explicitly named voice attribution, without guessing."""
    if "…" in label or "..." in label:
        return None
    if re.search(
        r"voice[ -]?over|закадр|многоголос|двухголос|одноголос|"
        r"коммент|commentary|\b(mvo|dvo|avo|vo)\b",
        label,
        re.I,
    ):
        return None
    if re.search(
        r"(?:^|[|;])\s*(?:d|p2?|a|mvo|dvo|avo)"
        r"(?:\s*,\s*(?:d|p2?|a|mvo|dvo|avo))+",
        label,
        re.I,
    ):
        return None
    matches = re.findall(
        r"(?:^|[|;\[(])\s*(?:озвучка|озвучивание|дубляж|audio|dubbing|dubbed)"
        r"\s*(?::|=|[-\u2013\u2014]\s+|\s+от\s+|\s+by\s+)"
        r"\s*([^|;\[\]()\r\n]{2,100})",
        label,
        re.I,
    )
    code = ""
    if not matches:
        coded = re.findall(
            r"(?:^|[|;])\s*(d|p2?|a)\s*[-\u2013\u2014]\s*"
            r"([^|;\[\]()\r\n]{2,100})",
            label,
            re.I,
        )
        if len(coded) != 1:
            return None
        code, value = coded[0]
    elif len(matches) == 1:
        value = matches[0]
    else:
        return None
    value = value.strip()
    if re.search(r"[,/;&+]|\s+(?:и|and)\s+", value, re.I):
        return None
    words = re.findall(r"[^\W_]+", value.casefold().replace("ё", "\u0435"))
    generic = {
        "русский",
        "русская",
        "русское",
        "russian",
        "\u0440\u0443\u0441",
        "rus",
        "ru",
        "оригинал",
        "original",
        "дубляж",
        "dub",
        "dubbed",
        "dubbing",
        "audio",
        "voice",
        "track",
        "default",
        "main",
        "дорожка",
        "озвучка",
        "перевод",
        "full",
        "полный",
        "official",
        "официальный",
        "профессиональный",
        "многоголосый",
        "двухголосый",
        "одноголосый",
        "неизвестно",
        "unknown",
        "d",
        "p",
        "p2",
        "a",
        "mvo",
        "dvo",
        "avo",
        "vo",
        "aac",
        "ac3",
        "eac3",
        "dts",
        "truehd",
        "stereo",
        "surround",
        "дублированный",
        "многоголосая",
        "авторский",
        "профессиональная",
        "дублирование",
        "дублированная",
        "дубляжная",
        "английский",
        "английская",
        "english",
        "eng",
        "translation",
        "студия",
        "studio",
        "неизвестный",
        "неизвестная",
        "без",
        "названия",
        "hd",
        "fhd",
        "uhd",
        "sd",
        "h264",
        "h265",
        "x264",
        "x265",
        "1080p",
        "720p",
        "480p",
        "2160p",
        "web",
        "webrip",
        "bluray",
        "bdrip",
        "hdrip",
        "webdl",
        "multi",
        "channel",
        "channels",
    }
    if (
        sum(c.isalpha() for c in value) < 3
        or not words
        or len(words) > 8
        or not any(
            word.isalpha() and len(word) >= 3 and word not in generic for word in words
        )
    ):
        return None
    name = " ".join(words)
    return f"{code.casefold()} {name}" if code else name


def track_attribution(label: str) -> str | None:
    return voice_attribution(label) or voice_attribution("Audio: " + label)


def release_voice(item: Candidate) -> str | None:
    if item.audio == Audio.ORIGINAL:
        return "original-russian"
    voice = voice_attribution(item.release.title)
    return f"named:{voice}" if voice else None


def voice_digest(voice: str | None) -> str | None:
    if not voice:
        return None
    return hashlib.sha256(voice.encode("utf-8")).hexdigest()


def rank(
    items: list[Candidate],
    target: Target,
    russian_original: bool,
    *,
    require_name: bool = True,
    allow_unverified_audio: bool = False,
) -> list[Candidate]:
    from app.matching import title_matches

    eligible = []
    for item in items:
        seeds = item.release.seeders
        if (
            not seeds
            or not item.compatible
            or not re.fullmatch(r"[a-f0-9]{40}(?:[a-f0-9]{24})?", item.identity)
        ):
            continue
        if item.audio == Audio.FOREIGN_UNVERIFIED:
            if russian_original or not allow_unverified_audio:
                continue
        elif (item.audio in {Audio.ORIGINAL, Audio.UNVERIFIED}) != russian_original:
            continue
        if seeds < 3 and item.audio != Audio.OFFICIAL:
            continue
        if item.series != (target.season is not None) or (
            item.year != target.year
            and not (item.series and item.year == target.season_year)
        ):
            continue
        if item.seasons and (
            target.season is None
            or not item.seasons[0] <= target.season <= item.seasons[1]
        ):
            continue
        if item.episodes and (
            target.episode is None
            or not item.episodes[0] <= target.episode <= item.episodes[1]
        ):
            continue
        if require_name and not title_matches(
            item.name, target.names, series=item.series
        ):
            continue
        tier = (
            0
            if item.audio == Audio.OFFICIAL and seeds >= 3
            else 1
            if item.audio == Audio.OFFICIAL
            else 2
        )
        eligible.append(
            (
                (
                    tier,
                    -{1080: 3, 720: 2, 480: 1}.get(item.resolution or 0, 0),
                    -seeds,
                    not item.verified,
                ),
                item,
            )
        )
    unique: dict[str, Candidate] = {}
    for _, item in sorted(eligible, key=lambda v: v[0]):
        unique.setdefault(item.identity, item)
    return list(unique.values())


SEASON = re.compile(
    r"(?<!\w)(?:s|сезон(?:ы)?\s*|seasons?\s*)(\d{1,3})"
    r"(?:\s*[-\u2013]\s*s?(\d{1,3}))?"
    r"(?:[ ._-]*(?:e|серия\s*)(\d{1,4})(?:\s*[-\u2013]\s*e?(\d{1,4}))?)?(?!\w)"
)


def describe(release: Release, russian_original: bool) -> Candidate | None:
    """Keep provisional Russian originals separate until stream inspection."""
    text = release.title.casefold()
    year = re.search(r"\b(19\d{2}|20\d{2})\b", text)
    if not year:
        return None
    season = SEASON.search(text)
    start = min(year.start(), season.start()) if season else year.start()
    details = text[start:]
    language = re.search(r"\b(ru|rus|russian|русск\w*)\b", details)
    audio = classify(details, russian_original) if language else None
    if not audio:
        if russian_original:
            if re.search(
                r"дубл|dub|voice|закадр|голос|коммент|commentary|\b(mvo|dvo|avo|vo|eng|english)\b",
                details,
            ):
                return None
            audio = Audio.UNVERIFIED
        else:
            audio = Audio.FOREIGN_UNVERIFIED
    height = re.search(r"\b(1080|720|480)p\b", details)
    seasons = episodes = None
    if season:
        seasons = (int(season[1]), int(season[2] or season[1]))
        if season[3] and seasons[0] == seasons[1]:
            episodes = (int(season[3]), int(season[4] or season[3]))
    return Candidate(
        release,
        text[:start],
        int(year[1]),
        bool(season or re.search(r"\b(series|сериал)\b", details)),
        audio,
        int(height[1]) if height else None,
        seasons=seasons,
        episodes=episodes,
    )
