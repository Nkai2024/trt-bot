"""Process-level configuration (environment variables).

Trading/strategy settings that users change at runtime live in the database
(see settings_store.py). Only deployment concerns live here.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class EnvConfig(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # Database. PostgreSQL in production (docker-compose), SQLite fallback for local dev.
    database_url: str = "sqlite:///./data/trt.db"

    # Fernet key used to encrypt secrets (Telegram token) at rest.
    # If empty, a key is generated once and stored in DATA_DIR/secret.key.
    trt_secret_key: str = ""

    # Optional admin token. When set, every /api and /ws call must send it
    # (Authorization: Bearer <token>  or  ?token=<token> for the websocket).
    admin_token: str = ""

    data_dir: str = "./data"
    okx_base_url: str = "https://www.okx.com"
    log_level: str = "INFO"
    cors_origins: str = "http://localhost:5173,http://localhost:8000"

    # Optional bootstrap of Telegram credentials from env (stored encrypted on first start).
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""

    # Local timezone used in alerts (IANA name, e.g. Africa/Lagos). Empty = server local time.
    display_timezone: str = ""

    # Path of the built frontend to serve (optional).
    frontend_dist: str = "../frontend/dist"

    @property
    def data_path(self) -> Path:
        p = Path(self.data_dir)
        p.mkdir(parents=True, exist_ok=True)
        return p


@lru_cache
def get_env() -> EnvConfig:
    return EnvConfig()
