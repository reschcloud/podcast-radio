# SPDX-FileCopyrightText: 2026 Michael Resch
# SPDX-License-Identifier: EUPL-1.2

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_BITRATE = re.compile(r"^(\d{2,3})k$")


class Settings(BaseSettings):
    """Runtime configuration. Values come from PODCAST_RADIO_* environment variables."""

    model_config = SettingsConfigDict(env_file=".env", env_prefix="PODCAST_RADIO_", extra="ignore")

    data_dir: Path = Path("/data")
    secret_key: str = "insecure-change-me"
    admin_user: str = "admin"
    admin_password: str = "admin"
    listen_port: int = 8000
    tz: str = Field(
        default="Europe/Vienna",
        validation_alias=AliasChoices("PODCAST_RADIO_TZ", "TZ"),
    )
    cookie_secure: bool = False
    session_max_age: int = 12 * 3600
    allow_insecure_defaults: bool = False
    log_level: str = "INFO"
    worker_enabled: bool = True
    update_check: bool = True

    bitrate: str = "96k"
    channels: int = 1
    prebuffer_seconds: int = 30
    refresh_minutes: int = 60
    min_free_mb: int = 500
    podcast_search: bool = True
    search_country: str = "AT"
    feed_timeout_seconds: int = 30
    download_timeout_seconds: int = 120
    worker_interval_seconds: int = 15
    max_streams: int = 50

    @field_validator("tz")
    @classmethod
    def _valid_timezone(cls, value: str) -> str:
        from zoneinfo import ZoneInfo

        try:
            ZoneInfo(value)
        except Exception as exc:
            raise ValueError(f"unknown timezone {value!r}") from exc
        return value

    @field_validator("bitrate")
    @classmethod
    def _valid_bitrate(cls, value: str) -> str:
        match = _BITRATE.fullmatch(value.strip().lower())
        if not match or not 32 <= int(match.group(1)) <= 320:
            raise ValueError("PODCAST_RADIO_BITRATE must look like 64k, 96k or 128k")
        return value.strip().lower()

    @field_validator("channels")
    @classmethod
    def _valid_channels(cls, value: int) -> int:
        if value not in (1, 2):
            raise ValueError("PODCAST_RADIO_CHANNELS must be 1 or 2")
        return value

    @field_validator("prebuffer_seconds")
    @classmethod
    def _valid_prebuffer(cls, value: int) -> int:
        if not 5 <= value <= 300:
            raise ValueError("PODCAST_RADIO_PREBUFFER_SECONDS must be between 5 and 300")
        return value

    @field_validator("refresh_minutes")
    @classmethod
    def _valid_refresh(cls, value: int) -> int:
        if value < 5:
            raise ValueError("PODCAST_RADIO_REFRESH_MINUTES must be at least 5")
        return value

    @field_validator("max_streams")
    @classmethod
    def _valid_max_streams(cls, value: int) -> int:
        if not 1 <= value <= 10000:
            raise ValueError("PODCAST_RADIO_MAX_STREAMS must be between 1 and 10000")
        return value

    @field_validator("search_country")
    @classmethod
    def _valid_search_country(cls, value: str) -> str:
        country = value.strip().upper()
        if not re.fullmatch(r"[A-Z]{2}", country):
            raise ValueError("PODCAST_RADIO_SEARCH_COUNTRY must be a two-letter country code")
        return country

    @field_validator("admin_user")
    @classmethod
    def _valid_admin_user(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("PODCAST_RADIO_ADMIN_USER must not be empty")
        if len(value) > 128 or any(ord(char) < 32 for char in value):
            raise ValueError("PODCAST_RADIO_ADMIN_USER contains invalid characters")
        return value

    @property
    def zone(self) -> ZoneInfo:
        return ZoneInfo(self.tz)

    @property
    def bitrate_kbps(self) -> int:
        match = _BITRATE.fullmatch(self.bitrate)
        assert match is not None
        return int(match.group(1))

    @property
    def bytes_per_second(self) -> float:
        return self.bitrate_kbps * 1000 / 8

    @property
    def db_path(self) -> Path:
        return self.data_dir / "podcast-radio.sqlite3"

    @property
    def media_dir(self) -> Path:
        return self.data_dir / "media"

    @property
    def tmp_dir(self) -> Path:
        return self.data_dir / "tmp"

    @property
    def backup_dir(self) -> Path:
        return self.data_dir / "backups"

    @property
    def database_url(self) -> str:
        return f"sqlite:///{self.db_path}"

    @property
    def using_default_secret(self) -> bool:
        return self.secret_key in {"insecure-change-me", "change-me"} or len(self.secret_key) < 32

    @property
    def insecure_reasons(self) -> list[str]:
        reasons: list[str] = []
        if self.using_default_secret:
            reasons.append("PODCAST_RADIO_SECRET_KEY is a default or shorter than 32 characters")
        if self.admin_password in {"admin", "change-me", ""} or len(self.admin_password) < 12:
            reasons.append(
                "PODCAST_RADIO_ADMIN_PASSWORD is empty, 'admin', 'change-me' or shorter "
                "than 12 characters"
            )
        return reasons

    def ensure_dirs(self) -> None:
        for path in (self.data_dir, self.media_dir, self.tmp_dir, self.backup_dir):
            path.mkdir(parents=True, exist_ok=True)


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    settings.ensure_dirs()
    return settings


def reset_settings() -> None:
    """Clear the cached settings (tests and reloads)."""
    get_settings.cache_clear()
