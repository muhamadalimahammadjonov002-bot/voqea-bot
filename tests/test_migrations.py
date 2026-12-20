from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect


def test_initial_migration_creates_schema_and_is_repeatable(
    tmp_path: Path, monkeypatch
) -> None:
    database_path = tmp_path / "migration.db"
    database_url = f"sqlite+aiosqlite:///{database_path.as_posix()}"
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.setenv("BOT_TOKEN", "migration-test-token")
    monkeypatch.setenv("ADMIN_IDS", "1")
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", database_url)

    command.upgrade(config, "head")
    command.upgrade(config, "head")

    engine = create_engine(f"sqlite:///{database_path.as_posix()}")
    try:
        inspector = inspect(engine)
        assert inspector.has_table("alembic_version")
        assert inspector.has_table("reactions")
        assert inspector.has_table("follows")
        assert inspector.has_table("bookmarks")
        referral_columns = {
            column["name"] for column in inspector.get_columns("referrals")
        }
        assert {"qualified", "qualified_at"} <= referral_columns
        assert "suspicious" in {
            column["name"] for column in inspector.get_columns("votes")
        }
        assert "suspicious" in {
            column["name"] for column in inspector.get_columns("reactions")
        }
        assert "display_name" in {
            column["name"] for column in inspector.get_columns("users")
        }
        assert "author_name" in {
            column["name"] for column in inspector.get_columns("stories")
        }
        assert "body" in {column["name"] for column in inspector.get_columns("stories")}
        assert "idempotency_key" in {
            column["name"] for column in inspector.get_columns("notifications")
        }
    finally:
        engine.dispose()


def test_migration_adds_columns_to_existing_bot_database(
    tmp_path: Path, monkeypatch
) -> None:
    database_path = tmp_path / "existing-bot.db"
    sqlite_url = f"sqlite:///{database_path.as_posix()}"
    engine = create_engine(sqlite_url)
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "CREATE TABLE users (id INTEGER PRIMARY KEY, telegram_id BIGINT NOT NULL "
                "UNIQUE, username VARCHAR(255), language VARCHAR(2) NOT NULL DEFAULT 'uz', "
                "streak INTEGER NOT NULL DEFAULT 0, last_active_date DATETIME, "
                "blocked BOOLEAN NOT NULL DEFAULT 0, referral_points INTEGER NOT NULL DEFAULT 0, "
                "contest_points INTEGER NOT NULL DEFAULT 0, notifications_enabled BOOLEAN "
                "NOT NULL DEFAULT 1, created_at DATETIME NOT NULL)"
            )
            connection.exec_driver_sql(
                "CREATE TABLE contests (id INTEGER PRIMARY KEY, title VARCHAR(255) NOT NULL, "
                "created_by BIGINT NOT NULL, is_active BOOLEAN NOT NULL, status VARCHAR(20) "
                "NOT NULL, starts_at DATETIME, ends_at DATETIME, prize_pool INTEGER NOT NULL, "
                "points_awarded BOOLEAN NOT NULL, started_at DATETIME NOT NULL, ended_at DATETIME)"
            )
            connection.exec_driver_sql(
                "CREATE TABLE stories (id INTEGER PRIMARY KEY, telegram_id BIGINT NOT NULL, "
                "category VARCHAR(40) NOT NULL, content_type VARCHAR(20) NOT NULL, text TEXT, "
                "file_id VARCHAR(512), caption TEXT, status VARCHAR(20) NOT NULL, "
                "channel_message_id INTEGER, contest_id INTEGER, content_hash VARCHAR(64), "
                "rejected_reason TEXT, created_at DATETIME NOT NULL)"
            )
            connection.exec_driver_sql(
                "CREATE TABLE notifications (id INTEGER PRIMARY KEY, telegram_id BIGINT NOT "
                "NULL, kind VARCHAR(40) NOT NULL, payload TEXT NOT NULL, delivered BOOLEAN NOT "
                "NULL, created_at DATETIME NOT NULL)"
            )
            connection.exec_driver_sql(
                "INSERT INTO users (id, telegram_id, created_at) VALUES (1, 42, CURRENT_TIMESTAMP)"
            )
            connection.exec_driver_sql(
                "INSERT INTO stories (id, telegram_id, category, content_type, status, "
                "created_at) VALUES (1, 42, 'real', 'text', 'pending', CURRENT_TIMESTAMP)"
            )
        engine.dispose()

        database_url = f"sqlite+aiosqlite:///{database_path.as_posix()}"
        monkeypatch.setenv("DATABASE_URL", database_url)
        monkeypatch.setenv("BOT_TOKEN", "migration-test-token")
        monkeypatch.setenv("ADMIN_IDS", "1")
        config = Config("alembic.ini")
        config.set_main_option("sqlalchemy.url", database_url)
        command.upgrade(config, "head")

        migrated_engine = create_engine(sqlite_url)
        try:
            inspector = inspect(migrated_engine)
            story_columns = {column["name"] for column in inspector.get_columns("stories")}
            assert {"author_id", "title", "body", "language", "anonymous", "views"} <= story_columns
            notification_columns = {
                column["name"] for column in inspector.get_columns("notifications")
            }
            assert {"status", "attempts", "available_at", "idempotency_key"} <= notification_columns
            assert {"qualified", "qualified_at"} <= {
                column["name"] for column in inspector.get_columns("referrals")
            }
            assert "display_name" in {
                column["name"] for column in inspector.get_columns("users")
            }
            with migrated_engine.connect() as connection:
                row = connection.exec_driver_sql(
                    "SELECT telegram_id, status FROM stories WHERE id = 1"
                ).one()
                assert row == (42, "pending")
        finally:
            migrated_engine.dispose()
    finally:
        engine.dispose()


def test_migration_converts_existing_votes_to_reactions(
    tmp_path: Path, monkeypatch
) -> None:
    database_path = tmp_path / "vote-migration.db"
    database_url = f"sqlite+aiosqlite:///{database_path.as_posix()}"
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.setenv("BOT_TOKEN", "migration-test-token")
    monkeypatch.setenv("ADMIN_IDS", "1")
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", database_url)

    command.upgrade(config, "5d224650755e")
    engine = create_engine(f"sqlite:///{database_path.as_posix()}")
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "INSERT INTO users (id, telegram_id, created_at) "
                "VALUES (1, 42, CURRENT_TIMESTAMP), (2, 43, CURRENT_TIMESTAMP)"
            )
            connection.exec_driver_sql(
                "INSERT INTO stories (id, telegram_id, category, content_type, status, "
                "created_at) VALUES (10, 100, 'real', 'text', 'approved', CURRENT_TIMESTAMP)"
            )
            connection.exec_driver_sql(
                "INSERT INTO votes (story_id, telegram_id, value, created_at) VALUES "
                "(10, 42, 1, CURRENT_TIMESTAMP), (10, 43, -1, CURRENT_TIMESTAMP)"
            )
    finally:
        engine.dispose()

    command.upgrade(config, "head")
    migrated_engine = create_engine(f"sqlite:///{database_path.as_posix()}")
    try:
        with migrated_engine.connect() as connection:
            reactions = connection.exec_driver_sql(
                "SELECT users.telegram_id, reactions.kind FROM reactions "
                "JOIN users ON users.id = reactions.user_id ORDER BY users.telegram_id"
            ).all()
            assert reactions == [(42, "like"), (43, "sad")]
    finally:
        migrated_engine.dispose()
