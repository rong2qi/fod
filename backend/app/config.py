from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from urllib.parse import urlparse

from cryptography.fernet import Fernet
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
    public_origin: str = ""
    oidc_issuer_url: str = ""
    oidc_client_id: str = ""
    oidc_client_secret: str = ""
    # Never generate this at runtime: a restart would invalidate pending OIDC
    # transactions and conceal a production secret-management error.
    auth_encryption_key: str = ""

    @property
    def resolved_frontend_dir(self) -> Path:
        if self.frontend_dir:
            return self.frontend_dir.resolve()
        return (Path(__file__).resolve().parents[2] / "frontend").resolve()

    @property
    def cors_origin_list(self) -> list[str]:
        return [item.strip() for item in self.cors_origins.split(",") if item.strip()]

    @property
    def external_base_url(self) -> str:
        return self.public_origin.rstrip("/")

    def validate_auth(self) -> None:
        auth_values = (
            self.public_origin,
            self.oidc_issuer_url,
            self.oidc_client_id,
            self.oidc_client_secret,
            self.auth_encryption_key,
        )
        if any(auth_values) and not all(auth_values):
            raise ValueError("OIDC BFF configuration is incomplete")
        if self.app_env == "production":
            if self.cors_origins or not all(auth_values):
                raise ValueError("production OIDC BFF configuration is incomplete or unsafe")
        if self.public_origin:
            origin = urlparse(self.public_origin)
            if origin.scheme != "https" or not origin.hostname or origin.username or origin.password or origin.path not in ("", "/") or origin.params or origin.query or origin.fragment:
                raise ValueError("PUBLIC_ORIGIN must be an https origin without path, credentials, query, or fragment")
        if self.oidc_issuer_url:
            issuer = urlparse(self.oidc_issuer_url)
            if issuer.scheme != "https" or not issuer.hostname or issuer.username or issuer.password or issuer.params or issuer.query or issuer.fragment:
                raise ValueError("OIDC_ISSUER_URL must be a safe absolute https URL")
        if self.auth_encryption_key:
            try:
                Fernet(self.auth_encryption_key.encode("ascii"))
            except Exception as exc:
                raise ValueError("AUTH_ENCRYPTION_KEY must be a valid Fernet key") from exc


@lru_cache
def get_settings() -> Settings:
    return Settings()
