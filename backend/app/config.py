from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", "backend/.env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "FOD Customer Flow API"
    app_env: str = "development"
    database_url: str = "sqlite:///./fod.db"
    timezone: str = Field(
        default="Asia/Shanghai",
        validation_alias=AliasChoices("APP_TIMEZONE", "TIMEZONE"),
    )
    log_level: str = "INFO"
    auto_create_schema: bool = Field(
        default=True,
        validation_alias=AliasChoices("AUTO_CREATE_SCHEMA", "APP_AUTO_CREATE_SCHEMA"),
    )
    seed_on_start: bool = True
    worker_interval_seconds: int = Field(default=300, ge=15)
    worker_run_once: bool = False
    worker_heartbeat_file: Path = Field(
        default=Path("/tmp/fod-worker-heartbeat"),
        validation_alias=AliasChoices("WORKER_HEARTBEAT_FILE", "APP_WORKER_HEARTBEAT_FILE"),
    )
    frontend_dir: Path | None = Field(
        default=None,
        validation_alias=AliasChoices("APP_FRONTEND_DIR", "FRONTEND_DIR"),
    )
    cors_origins: str = ""

    @property
    def resolved_frontend_dir(self) -> Path:
        if self.frontend_dir:
            return self.frontend_dir.resolve()
        return (Path(__file__).resolve().parents[2] / "frontend").resolve()

    @property
    def cors_origin_list(self) -> list[str]:
        return [item.strip() for item in self.cors_origins.split(",") if item.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
