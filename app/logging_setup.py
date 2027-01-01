"""Privacy-preserving, queued logging configuration."""

import builtins
import json
import logging
import logging.handlers
import queue
import sys
from copy import copy
from typing import IO, Any

import structlog
from structlog.contextvars import get_contextvars

from app.config.settings import Logging

_EVENTS = frozenset(
    {
        "release_selection",
        "video_dimensions",
        "release_attempt_failed",
        "startup",
        "shutdown",
        "job_started",
        "job_finished",
        "job_failed",
        "job_cancelled",
        "service_unavailable",
        "service_recovered",
        "cleanup_failed",
    }
)
_COMPONENTS = frozenset(
    {
        "app",
        "telegram",
        "database",
        "redis",
        "tmdb",
        "prowlarr",
        "qbittorrent",
        "download",
        "delivery",
        "media",
        "storage",
        "scheduler",
    }
)


class SafeQueueHandler(logging.handlers.QueueHandler):
    """Remove untrusted values before a record enters the logging queue."""

    def prepare(self, record: logging.LogRecord) -> logging.LogRecord:
        context = get_contextvars()
        data = record.msg if isinstance(record.msg, dict) else {}
        event = data.get("event")
        component = data.get("component", context.get("component"))
        job_id = data.get("job_id", context.get("job_id"))
        result: dict[str, Any] = {
            "event": event if isinstance(event, str) and event in _EVENTS else "log",
            "level": record.levelname.lower(),
        }
        if isinstance(component, str) and component in _COMPONENTS:
            result["component"] = component
        if type(job_id) is int and job_id > 0:
            result["job_id"] = job_id
        if event == "release_selection":
            for key in ("found", "parsed", "eligible"):
                if type(data.get(key)) is int:
                    result[key] = data[key]
        if event == "video_dimensions":
            for key in (
                "requested_width",
                "requested_height",
                "returned_width",
                "returned_height",
            ):
                if type(data.get(key)) is int and 0 <= data[key] <= 65535:
                    result[key] = data[key]
        if event == "release_attempt_failed":
            allowed = {
                "stage": {
                    "SEARCHING",
                    "FETCHING_METADATA",
                    "DOWNLOADING",
                    "VALIDATING",
                    "REMUXING",
                    "other",
                },
                "reason": {
                    "stale attempt",
                    "retained torrent",
                    "existing torrent",
                    "unverified magnet",
                    "already present",
                    "ownership mismatch",
                    "missing torrent",
                    "operation not confirmed",
                    "missing target",
                    "selection failed",
                    "rejected",
                    "ambiguous target",
                    "insufficient space",
                    "unsafe path",
                    "invalid file",
                    "invalid workspace",
                    "missing_audio",
                    "target_too_large",
                    "invalid_media",
                    "network",
                    "filesystem",
                    "authentication",
                    "other",
                },
            }
            for key, values in allowed.items():
                value = data.get(key)
                if isinstance(value, str) and value in values:
                    result[key] = value
        exc_info = record.exc_info
        if not exc_info and data.get("exc_info"):
            exc_info = sys.exc_info()
        if exc_info and exc_info[0]:
            error_type = exc_info[0]
            name = error_type.__name__
            if getattr(builtins, name, None) is error_type:
                result["exception_type"] = name
            else:
                result["exception_type"] = "Exception"
        safe = copy(record)
        safe.msg = result
        safe.args = ()
        safe.exc_info = None
        safe.exc_text = None
        safe.stack_info = None
        return safe


class SafeFormatter(logging.Formatter):
    def __init__(self, *, production: bool) -> None:
        super().__init__()
        self.production = production

    def format(self, record: logging.LogRecord) -> str:
        if self.production:
            return json.dumps(record.msg, ensure_ascii=False)
        data = record.msg if isinstance(record.msg, dict) else {}
        return " ".join(f"{key}={value}" for key, value in data.items())


class LoggingRuntime:
    """Own the listener and restore previous logging configuration on close."""

    def __init__(
        self,
        listener: logging.handlers.QueueListener,
        handler: logging.Handler,
        previous_handlers: list[logging.Handler],
        previous_level: int,
        previous_structlog: dict[str, Any],
        previous_loggers: list[tuple[logging.Logger, list[logging.Handler], bool]],
    ) -> None:
        self._listener = listener
        self._handler = handler
        self._previous_handlers = previous_handlers
        self._previous_level = previous_level
        self._previous_structlog = previous_structlog
        self._previous_loggers = previous_loggers

    def close(self) -> None:
        root = logging.getLogger()
        root.removeHandler(self._handler)
        self._listener.stop()
        self._handler.close()
        root.handlers = self._previous_handlers
        root.setLevel(self._previous_level)
        for logger, handlers, propagate in self._previous_loggers:
            logger.handlers = handlers
            logger.propagate = propagate
        structlog.configure(**self._previous_structlog)


def configure_logging(
    settings: Logging, stream: IO[str] | None = None
) -> LoggingRuntime:
    """Start queued logging. Call close from a non-event-loop shutdown boundary."""
    root = logging.getLogger()
    previous_handlers = root.handlers[:]
    previous_level = root.level
    previous_structlog = structlog.get_config()
    previous_loggers = []
    for candidate in logging.root.manager.loggerDict.values():
        if isinstance(candidate, logging.Logger):
            previous_loggers.append(
                (candidate, candidate.handlers[:], candidate.propagate)
            )
            candidate.handlers = []
            candidate.propagate = True
    records: queue.SimpleQueue[logging.LogRecord] = queue.SimpleQueue()
    handler = SafeQueueHandler(records)
    output = logging.StreamHandler(stream if stream is not None else sys.stderr)
    output.setFormatter(SafeFormatter(production=settings.environment == "production"))
    listener = logging.handlers.QueueListener(records, output)
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
        ],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=False,
    )
    root.handlers = [handler]
    root.setLevel(settings.level)
    listener.start()
    return LoggingRuntime(
        listener,
        handler,
        previous_handlers,
        previous_level,
        previous_structlog,
        previous_loggers,
    )
