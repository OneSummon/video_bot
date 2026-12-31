"""Configuration validation and environment loading."""

import pytest
from pydantic import ValidationError

from app.config import Settings


@pytest.fixture
def configured_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key, value in {
        "TELEGRAM__BOT_TOKEN": "secret-token",
        "TELEGRAM__PRIMARY_USER_ID": "100",
        "TELEGRAM__OWNER_USER_ID": "200",
        "REDIS__PASSWORD": "secret-redis",
        "INTEGRATIONS__TMDB_API_KEY": "secret-tmdb",
        "INTEGRATIONS__PROWLARR_API_KEY": "secret-prowlarr",
        "INTEGRATIONS__QBITTORRENT_USERNAME": "user",
        "INTEGRATIONS__QBITTORRENT_PASSWORD": "secret-qbit",
    }.items():
        monkeypatch.setenv(key, value)


def test_loads_defaults_and_credentials(configured_env: None) -> None:
    settings = Settings()
    assert settings.telegram.primary_user_id == 100
    assert settings.downloads.job_deadline_seconds == 1800
    assert settings.downloads.queue_capacity == 5
    assert settings.telegram.bot_token.get_secret_value() == "secret-token"
    assert "secret-token" not in repr(settings)


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("TELEGRAM__PRIMARY_USER_ID", "bad"),
        ("TELEGRAM__OWNER_USER_ID", "100"),
        ("TELEGRAM__BOT_TOKEN", ""),
        ("DOWNLOADS__QUEUE_CAPACITY", "-1"),
        ("DOWNLOADS__MIN_SECONDS", "1801"),
        ("TELEGRAM__TEST_DEFAULT_MINUTES", "1441"),
        ("DOWNLOADS__JOB_DEADLINE_SECONDS", "0"),
        ("INTEGRATIONS__TMDB_CONNECT_SECONDS", "11"),
        ("REDIS__ALERT_PERCENT", "90"),
        ("INTEGRATIONS__QBITTORRENT_PASSWORD", ""),
    ],
)
def test_rejects_invalid_settings(
    configured_env: None, monkeypatch: pytest.MonkeyPatch, name: str, value: str
) -> None:
    monkeypatch.setenv(name, value)
    with pytest.raises(ValidationError) as caught:
        Settings()
    assert "secret-" not in str(caught.value)
    assert "secret-" not in caught.value.json()


def test_missing_secret_fails(
    configured_env: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("REDIS__PASSWORD")
    with pytest.raises(ValidationError, match="redis"):
        Settings()


def test_invalid_input_is_hidden(
    configured_env: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TELEGRAM__PRIMARY_USER_ID", "secret-sentinel")
    with pytest.raises(ValidationError) as caught:
        Settings()
    assert "secret-sentinel" not in str(caught.value)
