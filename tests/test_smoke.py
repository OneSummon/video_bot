"""Verify the minimal application package can be imported asynchronously."""

import asyncio
import importlib
from pathlib import Path

import pytest


@pytest.mark.asyncio
async def test_app_imports_in_async_context(tmp_path: Path) -> None:
    """Keep the package importable while exercising an isolated async test."""
    marker = tmp_path / "marker.txt"
    marker.write_text("ready", encoding="utf-8")
    ready = asyncio.get_running_loop().create_future()
    ready.set_result(marker.read_text(encoding="utf-8"))
    app = importlib.import_module("app")

    assert app.__name__ == "app"
    assert await ready == "ready"
