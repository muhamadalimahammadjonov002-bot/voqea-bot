import asyncio
from collections.abc import AsyncIterator, Callable
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api import create_app
from app.config import Settings
from app.engine import create_async_engine_for_url
from app.rate_limit import InMemoryRateLimiter
from tests.auth_utils import TEST_TOKEN, build_init_data


@pytest.fixture
def settings() -> Settings:
    return Settings(bot_token=TEST_TOKEN, admin_ids={123456})


@pytest.fixture
def make_init_data() -> Callable[..., str]:
    return build_init_data


@pytest.fixture
async def api_app(
    settings: Settings,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[FastAPI]:
    database_path = tmp_path / "api.db"
    database_url = f"sqlite+aiosqlite:///{database_path.as_posix()}"
    monkeypatch.setenv("DATABASE_URL", database_url)
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", database_url)
    await asyncio.to_thread(command.upgrade, config, "head")

    engine = create_async_engine_for_url(database_url)
    session_factory = async_sessionmaker(
        engine, expire_on_commit=False, class_=AsyncSession
    )

    async def channel_member(telegram_id: int) -> bool:
        return True

    app = create_app(settings, session_factory, channel_member, enable_bot=False)
    app.state.database_url = database_url
    app.state.rate_limiter = InMemoryRateLimiter()
    yield app
    await engine.dispose()


@pytest.fixture
async def api_client(api_app: FastAPI) -> AsyncIterator[AsyncClient]:
    async with AsyncClient(
        transport=ASGITransport(app=api_app), base_url="http://testserver"
    ) as client:
        yield client


@pytest.fixture
def authorization_headers(make_init_data: Callable[..., str]):
    def build(user_id: int = 42, username: str = "ali") -> dict[str, str]:
        import time

        return {
            "Authorization": "tma "
            + make_init_data(
                auth_date=int(time.time()),
                user={"id": user_id, "first_name": username, "username": username},
                token=TEST_TOKEN,
            )
        }

    return build
