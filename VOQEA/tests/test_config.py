import pytest
from pydantic import ValidationError

from app.config import Settings, load_settings


def test_settings_hide_bot_token_from_repr() -> None:
    settings = Settings(bot_token="secret-token", admin_ids={123})
    assert "secret-token" not in repr(settings)


def test_settings_validate_ranges_and_cors() -> None:
    with pytest.raises(ValidationError):
        Settings(
            bot_token="secret-token",
            admin_ids={123},
            daily_story_limit=0,
        )
    with pytest.raises(ValidationError):
        Settings(
            bot_token="secret-token",
            admin_ids={123},
            cors_origins=["*"],
        )
    with pytest.raises(ValidationError):
        Settings(
            bot_token="secret-token",
            admin_ids={123},
            cors_origins=["http://localhost.attacker.test"],
        )


def test_settings_normalize_postgres_url() -> None:
    settings = Settings(
        bot_token="secret-token",
        admin_ids={123},
        database_url="postgresql://user:pass@db.example/voqea",
    )
    assert settings.database_url == "postgresql+asyncpg://user:pass@db.example/voqea"


def test_webhook_configuration_requires_secure_complete_pair() -> None:
    with pytest.raises(ValidationError):
        Settings(
            bot_token="secret-token",
            admin_ids={123},
            telegram_webhook_url="https://bot.example/webhook",
        )
    with pytest.raises(ValidationError):
        Settings(
            bot_token="secret-token",
            admin_ids={123},
            telegram_webhook_url="http://bot.example/webhook",
            telegram_webhook_secret="valid_secret",
        )
    with pytest.raises(ValidationError):
        Settings(
            bot_token="secret-token",
            admin_ids={123},
            telegram_webhook_url="https://bot.example/webhook",
            telegram_webhook_secret="not valid",
        )
    settings = Settings(
        bot_token="secret-token",
        admin_ids={123},
        telegram_webhook_url="https://bot.example",
        telegram_webhook_secret="valid_secret",
    )
    assert settings.telegram_webhook_url == "https://bot.example"


def test_load_settings_rejects_missing_required_values(monkeypatch) -> None:
    monkeypatch.setattr("app.config.load_dotenv", lambda **kwargs: None)
    monkeypatch.delenv("BOT_TOKEN", raising=False)
    monkeypatch.delenv("ADMIN_IDS", raising=False)
    with pytest.raises(ValidationError):
        load_settings()


def test_load_settings_reads_environment_without_echoing_secrets(monkeypatch) -> None:
    monkeypatch.setenv("BOT_TOKEN", "environment-secret-token")
    monkeypatch.setenv("ADMIN_IDS", "123,456")
    monkeypatch.setenv("DATABASE_URL", "sqlite+aiosqlite:///./test.db")
    settings = load_settings()
    assert settings.admin_ids == {123, 456}
    assert settings.bot_token.get_secret_value() == "environment-secret-token"


def test_load_settings_reads_optional_sentry_dsn(monkeypatch) -> None:
    monkeypatch.setattr("app.config.load_dotenv", lambda **kwargs: None)
    monkeypatch.setenv("BOT_TOKEN", "environment-secret-token")
    monkeypatch.setenv("ADMIN_IDS", "123")
    monkeypatch.setenv("SENTRY_DSN", "https://public@example.ingest.sentry.io/123")

    settings = load_settings()

    assert settings.sentry_dsn == "https://public@example.ingest.sentry.io/123"
