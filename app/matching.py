"""Conservative title and target selection from torrent metadata."""

import re
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Literal


@dataclass(frozen=True)
class Target:
    names: tuple[str, ...]
    year: int
    season: int | None = None
    episode: int | None = None
    season_year: int | None = None
    absolute_episode: int | None = None


@dataclass(frozen=True)
class File:
    path: str
    size: int


def normalize(value: str) -> str:
    return " ".join(re.findall(r"[^\W_]+", value.casefold().replace("ё", "\u0435")))


def season_from_folder(value: str) -> int | None:
    match = re.fullmatch(
        r"(?:(?:s|season|сезон)\s*0*(\d+)|0*(\d+)\s*(?:season|сезон))",
        normalize(value),
    )
    return int(match[1] or match[2]) if match else None


def title_matches(name: str, names: tuple[str, ...], *, series: bool) -> bool:
    """Match the full title and optionally a punctuated series subtitle."""
    parts = [name, *re.split(r"\s*/\s*", name)]
    for part in parts:
        normalized = normalize(part)
        for candidate in names:
            if not candidate.strip():
                continue
            if normalized == normalize(candidate):
                return True
            expected = candidate.casefold().replace("ё", "\u0435")
            pattern = rf"^\s*{re.escape(expected)}\s*(?:[.:]|[-\u2013\u2014]\s+)\s*\S"
            if series and re.match(pattern, part.casefold().replace("ё", "\u0435")):
                return True
    return False


def select_file(
    target: Target,
    name: str,
    kind: Literal["movie", "series"],
    year: int | None,
    files: list[File],
    *,
    size_limit: int | None = 2_000_000_000,
) -> File | None:
    series = target.season is not None
    if series != (kind == "series") or series != (target.episode is not None):
        return None
    if not year or (
        year != target.year and not (series and year == target.season_year)
    ):
        return None
    names = {normalize(n) for n in target.names if n.strip()}
    if not normalize(name) or not title_matches(name, target.names, series=series):
        return None
    candidates = []
    absolute_files: dict[int, list[File]] = {}
    if series and target.absolute_episode is not None:
        for file in files:
            path = PurePosixPath(file.path.replace("\\", "/"))
            if (
                path.is_absolute()
                or ".." in path.parts
                or path.suffix.lower() not in {".mp4", ".mkv", ".avi"}
            ):
                continue
            found_number = re.search(
                r"сезон\s*№?\s*\d+\s*\.\s*серия\s*№?\s*(\d+)(?!\d|\s*[-+]\s*\d)",
                path.stem.casefold(),
            )
            if found_number:
                absolute_files.setdefault(int(found_number[1]), []).append(file)
    for file in files:
        path = PurePosixPath(file.path.replace("\\", "/"))
        if (
            path.is_absolute()
            or ".." in path.parts
            or path.suffix.lower() not in {".mp4", ".mkv", ".avi"}
        ):
            continue
        stem = normalize(str(path.with_suffix("")))
        if re.search(
            r"\b(samples?|extras?|trailers?|bonus|behind the scenes|"
            r"трейлер|допы|сэмпл)\b",
            stem,
        ):
            continue
        pairs = re.findall(
            r"\b(?:s|сезон )0*(\d+) *(?:e|серия )0*(\d+)\b|\b(\d+)x(\d+)\b", stem
        )
        if series:
            found = re.search(
                r"сезон\s*№?\s*(\d+)\s*\.\s*серия\s*№?\s*(\d+)(?!\d|\s*[-+]\s*\d)",
                path.stem.casefold(),
            )
            absolute = target.absolute_episode
            if (
                found
                and absolute is not None
                and absolute <= len(absolute_files)
                and int(found[2]) == absolute
                and all(
                    len(absolute_files.get(i, [])) == 1 for i in range(1, absolute + 1)
                )
            ):
                match = (target.season or 0, target.episode or 0)
            elif len(pairs) == 1:
                a, b, c, d = pairs[0]
                match = (int(a or c), int(b or d))
                if re.search(r"e\d+\s*[-+]\s*e?\d+", file.path, re.I):
                    continue
            elif not pairs and found and int(found[1]) == 1 and target.season == 1:
                match = (int(found[1]), int(found[2]))
            elif not pairs and not found:
                season_folders = set()
                for part in path.parts[:-1]:
                    folder = season_from_folder(part)
                    if folder is not None:
                        season_folders.add(folder)
                number = re.match(
                    r"^0*(\d{1,3})(?!\d)(?:(?:\s*[._-]\s*|\s+)(?!\d)|$)",
                    path.stem,
                )
                combined = re.match(
                    r"^0*(\d{1,2})(\d{2})(?!\d)"
                    r"(?:(?:\s*[._-]\s*|\s+)(?!\d)|$)",
                    path.stem,
                )
                if len(season_folders) != 1 or not number:
                    continue
                folder_season = next(iter(season_folders))
                if combined and int(combined[1]) == folder_season:
                    match = (folder_season, int(combined[2]))
                else:
                    match = (folder_season, int(number[1]))
            else:
                continue
            if match != (target.season, target.episode):
                continue
        elif (
            pairs
            or not any(
                re.match(rf"^{re.escape(n)}(?: |$)", normalize(path.stem))
                for n in names
            )
            or any(
                int(y) != year
                for y in re.findall(r"\b(?:19|20)\d{2}\b", normalize(path.stem))
                if y not in normalize(name).split()
            )
        ):
            continue
        if file.size > 0 and (size_limit is None or file.size <= size_limit):
            candidates.append(file)
    if len(candidates) == 1:
        return candidates[0]
    return None
