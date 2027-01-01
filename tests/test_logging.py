"""Verify log privacy, formatting, and context isolation."""

import asyncio
import io
import json
import logging

import pytest
import structlog
from structlog.contextvars import bound_contextvars

from app.config.settings import Logging
from app.logging_setup import configure_logging


@pytest.mark.asyncio
async def test_concurrent_contexts_and_private_data_are_isolated() -> None:
    output = io.StringIO()
    runtime = configure_logging(Logging(), output)
    ready = asyncio.Event()
    reached = 0

    async def job(job_id: int) -> None:
        nonlocal reached
        with bound_contextvars(job_id=job_id, component="download"):
            reached += 1
            if reached == 2:
                ready.set()
            await asyncio.wait_for(ready.wait(), timeout=3)
            structlog.get_logger().info(
                "job_started",
                **{"password": "sentinel-secret", "message": "sentinel-private"},
            )

    try:
        await asyncio.gather(job(1), job(2))
        try:
            raise ValueError("sentinel-exception")
        except ValueError:
            logging.getLogger("external").exception("sentinel-library")
    finally:
        runtime.close()

    text = output.getvalue()
    assert "sentinel" not in text
    records = [json.loads(line) for line in text.splitlines()]
    jobs = [record for record in records if record["event"] == "job_started"]
    assert {record["job_id"] for record in jobs} == {1, 2}
    assert all(record["component"] == "download" for record in jobs)
    assert records[-1]["exception_type"] == "ValueError"
    assert records[-1]["level"] == "error"


def test_development_output_and_level_filter() -> None:
    output = io.StringIO()
    runtime = configure_logging(
        Logging(environment="development", level="WARNING"), output
    )
    try:
        structlog.get_logger().info("job_started")
        structlog.get_logger().warning("job_failed", **{"token": "sentinel-secret"})
    finally:
        runtime.close()
    assert "job_started" not in output.getvalue()
    assert "job_failed" in output.getvalue()
    assert "sentinel" not in output.getvalue()


def test_existing_third_party_handler_is_isolated_and_restored() -> None:
    output = io.StringIO()
    external_output = io.StringIO()
    external = logging.getLogger("external.test")
    handler = logging.StreamHandler(external_output)
    original_propagation = external.propagate
    external.addHandler(handler)
    external.propagate = False
    runtime = configure_logging(Logging(), output)
    try:
        external.warning("sentinel-external")
    finally:
        runtime.close()
        assert handler in external.handlers
        assert external.propagate is False
        external.removeHandler(handler)
        external.propagate = original_propagation
    assert "sentinel" not in output.getvalue()
    assert external_output.getvalue() == ""


def test_structlog_exception_omits_private_data() -> None:
    output = io.StringIO()
    runtime = configure_logging(Logging(), output)
    try:
        try:
            raise RuntimeError("sentinel-exception")
        except RuntimeError:
            structlog.get_logger().exception(
                "job_failed", component="sentinel-component", job_id="sentinel-id"
            )
    finally:
        runtime.close()
    record = json.loads(output.getvalue())
    assert record["exception_type"] == "RuntimeError"
    assert "sentinel" not in output.getvalue()


def test_attempt_diagnostics_exclude_untrusted_values() -> None:
    output = io.StringIO()
    runtime = configure_logging(Logging(), output)
    try:
        log = structlog.get_logger()
        log.warning(
            "release_attempt_failed",
            component="download",
            job_id=7,
            stage="FETCHING_METADATA",
            reason="unverified magnet",
        )
        log.warning(
            "release_attempt_failed",
            component="download",
            job_id=7,
            stage="sentinel-secret",
            reason="sentinel-secret",
        )
    finally:
        runtime.close()
    records = [json.loads(line) for line in output.getvalue().splitlines()]
    assert records[0]["stage"] == "FETCHING_METADATA"
    assert records[0]["reason"] == "unverified magnet"
    assert "sentinel-secret" not in output.getvalue()
    assert "stage" not in records[1] and "reason" not in records[1]
