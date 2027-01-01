"""Verify entry-point setup and logging teardown."""

from unittest.mock import MagicMock

import pytest

from app import main
from app.bootstrap import ApplicationNotReadyError
from app.config.settings import Logging


def test_unassembled_app_reports_failure_and_closes_logging(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    settings = MagicMock()
    settings.logging = Logging()
    runtime = MagicMock()
    monkeypatch.setattr(main, "Settings", lambda: settings)
    configure = MagicMock(return_value=runtime)
    monkeypatch.setattr(main, "configure_logging", configure)

    async def unavailable(_: object) -> None:
        raise ApplicationNotReadyError

    monkeypatch.setattr(main, "run", unavailable)
    assert main.main() == 1
    assert "not assembled yet" in capsys.readouterr().err
    configure.assert_called_once_with(settings.logging)
    runtime.close.assert_called_once_with()


def test_logging_closes_when_application_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = MagicMock()
    runtime = MagicMock()
    monkeypatch.setattr(main, "Settings", lambda: settings)
    monkeypatch.setattr(main, "configure_logging", lambda _: runtime)

    async def fail(_: object) -> None:
        raise RuntimeError("unexpected failure")

    monkeypatch.setattr(main, "run", fail)
    with pytest.raises(RuntimeError, match="unexpected failure"):
        main.main()
    runtime.close.assert_called_once_with()
