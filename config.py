"""Application configuration, loaded from `.env`."""

from os import path
from typing import Annotated, Optional

from pydantic import field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

BASE_DIR = path.abspath(path.dirname(__file__))


class Settings(BaseSettings):
    """Broiest Chat API settings."""

    model_config = SettingsConfigDict(env_file=path.join(BASE_DIR, ".env"), extra="ignore")

    APP_NAME: str = "Broiest Chat API"
    DESCRIPTION: str = (
        "Read-only access to Chatango chat logs, shaped for LLMs: discover rooms, spot trending topics, "
        "and pull compact transcripts. Usernames are real; IPs, emails and phone numbers are redacted."
    )
    # Defaults to production so a missing ENVIRONMENT never silently turns off API-key auth.
    ENVIRONMENT: str = "production"
    SECRET_KEY: Optional[str] = None

    # Database
    SQLALCHEMY_DATABASE_URI: str = "sqlite+aiosqlite://"
    SQLALCHEMY_DATABASE_NAME: str = "broiestbot"
    SQLALCHEMY_DATABASE_PEM: Optional[str] = None  # CA certificate: inline PEM text or a file path
    DB_POOL_SIZE: int = 5
    DB_MAX_OVERFLOW: int = 5
    DB_POOL_RECYCLE: int = 1800

    # Auth: comma-separated keys, so they can be rotated without downtime.
    API_KEYS: Annotated[list[str], NoDecode] = []

    # Noise filtering
    BOT_USERNAMES: Annotated[list[str], NoDecode] = ["BROIESTBOT", "ACLEEBOT", "LMAOLOVER"]

    # Rooms `/chats` and `get_chats` read when no room is given (pass `room=*` for every room).
    DEFAULT_CHAT_ROOMS: Annotated[list[str], NoDecode] = ["lmaolove2", "onlyonaclee"]

    # Hard limits
    MAX_WINDOW_DAYS: int = 30
    MAX_PAGE_LIMIT: int = 3000
    MAX_TRANSCRIPT_CHARS: int = 200_000
    MAX_SCAN_ROWS: int = 50_000

    @field_validator("API_KEYS", "BOT_USERNAMES", "DEFAULT_CHAT_ROOMS", mode="before")
    @classmethod
    def _split_csv(cls, value):
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

    @property
    def is_production(self) -> bool:
        return self.ENVIRONMENT.strip().lower() in ("production", "prod")

    @property
    def is_development(self) -> bool:
        """Local development: API keys are not required."""
        return self.ENVIRONMENT.strip().lower() in ("development", "dev")


settings = Settings()
