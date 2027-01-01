"""Job-local paths, disk and clock budgets."""

import shutil
from dataclasses import dataclass
from pathlib import Path

from app.config.settings import Downloads


@dataclass(frozen=True)
class Workspace:
    root: Path
    job: int

    @property
    def path(self) -> Path:
        if self.job <= 0 or not self.root.is_absolute():
            raise ValueError("invalid workspace")
        return self.root / f"job_{self.job}"

    @property
    def source(self) -> Path:
        return self.path / "source"

    @property
    def output(self) -> Path:
        return self.path / "output" / "video.mp4"

    def check(self, path: Path) -> Path:
        if (
            ".." in path.parts
            or path.resolve() != path
            or not path.is_relative_to(self.path)
        ):
            raise ValueError("unsafe path")
        return path

    def input(self, name: str) -> Path:
        p = Path(name)
        if p.is_absolute() or "\\" in name or not p.parts:
            raise ValueError("invalid file")
        return self.check(self.source / p)

    def create(self) -> None:
        self.check(self.path).mkdir(parents=True, exist_ok=False)
        for path in [self.source, self.output.parent]:
            self.check(path).mkdir(parents=True, exist_ok=True)
        self.check(self.output)

    def delete(self) -> None:
        if self.check(self.path).exists():
            shutil.rmtree(self.path)


def fits(
    free: int, target: int, boundary: int, *, remux: bool = True, existing: int = 0
) -> bool:
    if min(target, boundary, existing) < 0 or existing > target + boundary:
        raise ValueError("invalid byte counts")
    return free >= 1_000_000_000 + target + boundary - existing + (
        target if remux else 0
    )


def duration(size: int, cfg: Downloads) -> float:
    return min(
        cfg.max_seconds, max(cfg.min_seconds, size / cfg.calculation_bytes_per_second)
    )


@dataclass
class Transfer:
    cfg: Downloads
    deadline: float
    start: float
    size: int
    received: int = 0
    changed: float = 0

    def limit(self) -> float:
        stall = (
            self.changed + self.cfg.stall_seconds
            if self.received
            else self.start + self.cfg.first_data_seconds
        )
        return min(self.deadline, self.start + duration(self.size, self.cfg), stall)

    def update(self, now: float, received: int) -> None:
        if now >= self.limit():
            raise TimeoutError
        if received > self.received:
            self.received = received
            self.changed = now


def send_limit(now: float, deadline: float, cfg: Downloads) -> float:
    if now >= deadline:
        raise TimeoutError
    return deadline + cfg.send_extension_seconds
