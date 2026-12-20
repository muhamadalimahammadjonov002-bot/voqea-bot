import os
import re
from urllib.parse import urlsplit

from dotenv import load_dotenv
from pydantic import BaseModel, Field, SecretStr, field_validator, model_validator


class Settings(BaseModel):
    bot_token: SecretStr = Field(repr=False, min_length=1)
    admin_ids: set[int] = Field(min_length=1)
    channel_id: str = "@VoqeaUz"
    database_url: str = "sqlite+aiosqlite:///./voqea.db"
    contest_title: str = "VOQEA haftalik hikoyalar tanlovi"
    blocked_words: set[str] = Field(default_factory=set)
    spam_cooldown_seconds: int = Field(default=60, ge=0)
    daily_story_limit: int = Field(default=5, ge=1)
    telegram_init_data_max_age_seconds: int = Field(default=86400, ge=60, le=86400)
    api_requests_per_minute: int = Field(default=120, ge=1, le=6000)
    telegram_webhook_url: str | None = None
    telegram_webhook_secret: SecretStr | None = Field(default=None, repr=False)
    sentry_dsn: str | None = None
    cors_origins: list[str] = Field(
        default_factory=lambda: ["http://localhost:5173", "http://127.0.0.1:5173"]
    )

    @model_validator(mode="after")
    def validate_webhook(self) -> "Settings":
        if self.telegram_webhook_url is None and self.telegram_webhook_secret is None:
            return self
        if self.telegram_webhook_url is None or self.telegram_webhook_secret is None:
            raise ValueError(
                "TELEGRAM_WEBHOOK_URL and TELEGRAM_WEBHOOK_SECRET must be set together"
            )
        parsed = urlsplit(self.telegram_webhook_url)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.query
            or parsed.fragment
            or parsed.username
            or parsed.password
        ):
            raise ValueError("TELEGRAM_WEBHOOK_URL must be an HTTPS URL without query or fragment")
        secret = self.telegram_webhook_secret.get_secret_value()
        if not 1 <= len(secret) <= 256 or not re.fullmatch(r"[A-Za-z0-9_-]+", secret):
            raise ValueError("TELEGRAM_WEBHOOK_SECRET has invalid Telegram secret-token characters")
        return self

    @field_validator("admin_ids")
    @classmethod
    def validate_admin_ids(cls, admin_ids: set[int]) -> set[int]:
        if any(admin_id < 1 for admin_id in admin_ids):
            raise ValueError("ADMIN_IDS must contain positive Telegram user IDs")
        return admin_ids

    @field_validator("bot_token")
    @classmethod
    def reject_placeholder_token(cls, value: SecretStr) -> SecretStr:
        if value.get_secret_value() == "PASTE_YOUR_BOT_TOKEN_HERE":
            raise ValueError("BOT_TOKEN must be set to a real Telegram bot token")
        return value

    @field_validator("database_url")
    @classmethod
    def validate_database_url(cls, value: str) -> str:
        if value.startswith("postgresql://"):
            return value.replace("postgresql://", "postgresql+asyncpg://", 1)
        if not value.startswith(("sqlite+aiosqlite://", "postgresql+asyncpg://")):
            raise ValueError("DATABASE_URL must use SQLite+aiosqlite or PostgreSQL+asyncpg")
        return value

    @field_validator("cors_origins")
    @classmethod
    def validate_cors_origins(cls, origins: list[str]) -> list[str]:
        return validate_cors_origins(origins)


def validate_cors_origins(origins: list[str]) -> list[str]:
    if "*" in origins:
        raise ValueError("CORS_ORIGINS cannot contain a wildcard")
    for origin in origins:
        parsed = urlsplit(origin)
        local_http = parsed.scheme == "http" and parsed.hostname in {
            "localhost",
            "127.0.0.1",
        }
        secure_origin = parsed.scheme == "https"
        if (
            not (local_http or secure_origin)
            or not parsed.hostname
            or parsed.path not in ("", "/")
            or parsed.query
            or parsed.fragment
            or parsed.username
            or parsed.password
        ):
            raise ValueError(
                "CORS_ORIGINS must contain HTTPS origins or local development origins"
            )
    return origins


def load_cors_origins() -> list[str]:
    load_dotenv(override=False)
    raw_origins = os.getenv("CORS_ORIGINS")
    origins = (
        [origin.strip() for origin in raw_origins.split(",") if origin.strip()]
        if raw_origins is not None
        else ["http://localhost:5173", "http://127.0.0.1:5173"]
    )
    return validate_cors_origins(origins)


def load_settings() -> Settings:
    load_dotenv(override=False)
    raw_admins = os.getenv("ADMIN_IDS", "").strip()
    admins = {int(part.strip()) for part in raw_admins.split(",") if part.strip()}
    raw_blocked_words = os.getenv("BLOCKED_WORDS", "")
    blocked_words = {
        word.strip().lower() for word in raw_blocked_words.split(",") if word.strip()
    }
    return Settings(
        bot_token=SecretStr(os.getenv("BOT_TOKEN", "").strip()),
        admin_ids=admins,
        channel_id=os.getenv("CHANNEL_ID", "@VoqeaUz").strip(),
        database_url=os.getenv(
            "DATABASE_URL", "sqlite+aiosqlite:///./voqea.db"
        ).strip(),
        contest_title=os.getenv(
            "CONTEST_TITLE", "VOQEA haftalik hikoyalar tanlovi"
        ).strip(),
        blocked_words=blocked_words,
        spam_cooldown_seconds=int(os.getenv("SPAM_COOLDOWN_SECONDS", "60")),
        daily_story_limit=int(os.getenv("DAILY_STORY_LIMIT", "5")),
        telegram_init_data_max_age_seconds=int(
            os.getenv("TELEGRAM_INIT_DATA_MAX_AGE_SECONDS", "86400")
        ),
        api_requests_per_minute=int(os.getenv("API_REQUESTS_PER_MINUTE", "120")),
        telegram_webhook_url=os.getenv("TELEGRAM_WEBHOOK_URL") or None,
        telegram_webhook_secret=(
            SecretStr(os.environ["TELEGRAM_WEBHOOK_SECRET"])
            if os.getenv("TELEGRAM_WEBHOOK_SECRET")
            else None
        ),
        sentry_dsn=os.getenv("SENTRY_DSN") or None,
        cors_origins=load_cors_origins(),
    )
