"""Validated application settings loaded from the environment."""

from pathlib import Path
from typing import Annotated, Any, Literal, Self, cast

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    ValidationError,
    field_validator,
    model_validator,
)
from pydantic_core import InitErrorDetails
from pydantic_settings import BaseSettings, SettingsConfigDict

Positive = Annotated[int, Field(gt=0)]
NonNegative = Annotated[int, Field(ge=0)]


class Group(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True, frozen=True)


class Telegram(Group):
    bot_token: SecretStr
    primary_user_id: Positive
    owner_user_id: Positive
    test_min_minutes: Positive = 1
    test_default_minutes: Positive = 60
    test_max_minutes: Positive = 1440
    api_url: str = "http://telegram:8081"

    @model_validator(mode="after")
    def validate_relationships(self) -> Self:
        if self.primary_user_id == self.owner_user_id:
            raise ValueError("primary user and owner must be different")
        if not (
            self.test_min_minutes <= self.test_default_minutes <= self.test_max_minutes
        ):
            raise ValueError("test duration limits must contain the default")
        return self


class Database(Group):
    path: Path = Path("/data/database/video-bot.sqlite3")
    backup_path: Path = Path("/data/backups")


class Redis(Group):
    password: SecretStr
    host: str = "redis"
    port: Annotated[int, Field(ge=1, le=65535)] = 6379
    alert_percent: Annotated[int, Field(ge=1, le=100)] = 80
    stop_writes_percent: Annotated[int, Field(ge=1, le=100)] = 90

    @model_validator(mode="after")
    def validate_thresholds(self) -> Self:
        if self.alert_percent >= self.stop_writes_percent:
            raise ValueError("Redis alert threshold must precede write suspension")
        return self


class Integrations(Group):
    sources_verified: bool = False
    tmdb_api_key: SecretStr
    prowlarr_api_key: SecretStr
    qbittorrent_username: str = Field(min_length=1)
    qbittorrent_password: SecretStr
    tmdb_url: str = "https://api.themoviedb.org"
    prowlarr_url: str = "http://prowlarr:9696"
    qbittorrent_url: str = "http://qbittorrent:8080"
    tmdb_connect_seconds: Positive = 5
    tmdb_total_seconds: Positive = 10
    prowlarr_connect_seconds: Positive = 5
    prowlarr_total_seconds: Positive = 30
    qbittorrent_connect_seconds: Positive = 3
    qbittorrent_total_seconds: Positive = 5
    health_connect_seconds: Positive = 3
    health_total_seconds: Positive = 5

    @model_validator(mode="after")
    def validate_timeouts(self) -> Self:
        pairs = (
            (self.tmdb_connect_seconds, self.tmdb_total_seconds),
            (self.prowlarr_connect_seconds, self.prowlarr_total_seconds),
            (self.qbittorrent_connect_seconds, self.qbittorrent_total_seconds),
            (self.health_connect_seconds, self.health_total_seconds),
        )
        if any(connect > total for connect, total in pairs):
            raise ValueError("connect timeout cannot exceed total timeout")
        return self


class Downloads(Group):
    path: Path = Path("/data/downloads")
    metadata_seconds: Positive = 60
    first_data_seconds: Positive = 120
    stall_seconds: Positive = 180
    min_seconds: Positive = 300
    max_seconds: Positive = 1800
    calculation_bytes_per_second: Positive = 1_250_000
    queue_capacity: NonNegative = 5
    release_attempts: Positive = 5
    job_deadline_seconds: Positive = 1800
    send_extension_seconds: Positive = 600
    service_recovery_seconds: Positive = 60
    uncertain_retention_seconds: Positive = 3600
    uncertain_response_seconds: Positive = 600
    cancel_confirmation_seconds: Positive = 30
    send_retry_delays_seconds: tuple[Positive, Positive, Positive] = (5, 15, 30)

    @model_validator(mode="after")
    def validate_timeouts(self) -> Self:
        if self.min_seconds > self.max_seconds:
            raise ValueError("minimum download timeout exceeds maximum")
        return self


class Scheduler(Group):
    disk_check_seconds: Positive = 300
    redis_check_seconds: Positive = 300
    unknown_delivery_check_seconds: Positive = 30
    security_summary_check_seconds: Positive = 60
    health_check_seconds: Positive = 300
    backup_hour: Annotated[int, Field(ge=0, le=23)] = 4


class Logging(Group):
    environment: Literal["development", "production"] = "production"
    level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"


class Settings(BaseSettings):
    """Load once at the application composition boundary."""

    model_config = SettingsConfigDict(
        env_nested_delimiter="__",
        hide_input_in_errors=True,
        frozen=True,
    )

    telegram: Telegram
    database: Database = Field(default_factory=Database)
    redis: Redis
    integrations: Integrations
    downloads: Downloads = Field(default_factory=Downloads)
    scheduler: Scheduler = Field(default_factory=Scheduler)
    logging: Logging = Field(default_factory=Logging)
    personalization_probability: Annotated[float, Field(ge=0, le=1)] = 0.3
    personalization_cooldown_seconds: Positive = 1800

    def __init__(self, **values: Any) -> None:
        try:
            super().__init__(**values)
        except ValidationError as error:
            details = error.errors(include_url=False)
            for detail in details:
                detail["input"] = None
            raise ValidationError.from_exception_data(
                error.title, cast("list[InitErrorDetails]", details), hide_input=True
            ) from None

    @field_validator("telegram", "redis", "integrations")
    @classmethod
    def validate_nonempty_secrets(cls, value: Group) -> Group:
        for field in type(value).model_fields:
            secret = getattr(value, field)
            if isinstance(secret, SecretStr) and not secret.get_secret_value().strip():
                raise ValueError("secret must not be empty")
        return value
