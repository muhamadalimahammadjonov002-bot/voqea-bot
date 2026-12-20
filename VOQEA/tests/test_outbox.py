import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from aiogram.exceptions import TelegramForbiddenError, TelegramNetworkError
from aiogram.methods import SendMessage
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.engine import create_async_engine_for_url
from app.models import Base, Notification, User
from app.outbox import NotificationWorker, split_message


class FakeBot:
    def __init__(self) -> None:
        self.sent: list[tuple[int | str, str, str | None]] = []
        self.markups = []
        self.failure: Exception | None = None

    async def send_message(
        self,
        chat_id: int | str,
        text: str,
        *,
        parse_mode: str | None = None,
        reply_markup=None,
    ) -> None:
        if self.failure is not None:
            failure = self.failure
            self.failure = None
            raise failure
        self.sent.append((chat_id, text, parse_mode))
        self.markups.append(reply_markup)


@pytest.fixture
async def outbox_sessions(tmp_path) -> async_sessionmaker[AsyncSession]:
    engine = create_async_engine_for_url(
        f"sqlite+aiosqlite:///{(tmp_path / 'outbox.db').as_posix()}"
    )
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    yield sessions
    await engine.dispose()


async def add_notification(
    sessions: async_sessionmaker[AsyncSession],
    *,
    payload: str = "Hello",
    telegram_id: int = 42,
) -> int:
    async with sessions() as session:
        async with session.begin():
            session.add(User(telegram_id=telegram_id, notifications_enabled=True))
            notification = Notification(
                telegram_id=telegram_id,
                kind="test",
                payload=payload,
            )
            session.add(notification)
            await session.flush()
            return notification.id


@pytest.mark.asyncio
async def test_worker_delivers_plain_text_and_marks_outbox_record(
    outbox_sessions: async_sessionmaker[AsyncSession],
) -> None:
    notification_id = await add_notification(
        outbox_sessions, payload="<b>untrusted</b>"
    )
    bot = FakeBot()
    worker = NotificationWorker(bot, outbox_sessions, minimum_interval=0)

    assert await worker.deliver_batch() == 1
    assert bot.sent == [(42, "<b>untrusted</b>", None)]
    async with outbox_sessions() as session:
        notification = await session.get(Notification, notification_id)
        assert notification is not None
        assert notification.status == "delivered"
        assert notification.delivered is True
        assert notification.locked_at is None


@pytest.mark.asyncio
async def test_worker_retries_transient_failures_with_backoff(
    outbox_sessions: async_sessionmaker[AsyncSession],
) -> None:
    notification_id = await add_notification(outbox_sessions)
    bot = FakeBot()
    bot.failure = TelegramNetworkError(
        SendMessage(chat_id=42, text="Hello"),
        "temporary network failure",
    )
    worker = NotificationWorker(
        bot,
        outbox_sessions,
        minimum_interval=0,
        base_backoff_seconds=7,
    )

    assert await worker.deliver_batch() == 1
    async with outbox_sessions() as session:
        notification = await session.get(Notification, notification_id)
        assert notification is not None
        assert notification.status == "retry"
        assert notification.attempts == 1
        available_at = notification.available_at
        if available_at.tzinfo is None:
            available_at = available_at.replace(tzinfo=UTC)
        assert available_at >= datetime.now(UTC) + timedelta(seconds=6)
        notification.available_at = datetime.now(UTC) - timedelta(seconds=1)
        await session.commit()

    assert await worker.deliver_batch() == 1
    async with outbox_sessions() as session:
        notification = await session.get(Notification, notification_id)
        assert notification is not None
        assert notification.status == "delivered"
        assert notification.attempts == 2


@pytest.mark.asyncio
async def test_forbidden_delivery_marks_user_blocked_and_notifications_off(
    outbox_sessions: async_sessionmaker[AsyncSession],
) -> None:
    notification_id = await add_notification(outbox_sessions)
    bot = FakeBot()
    bot.failure = TelegramForbiddenError(
        SendMessage(chat_id=42, text="Hello"),
        "bot was blocked by the user",
    )
    worker = NotificationWorker(bot, outbox_sessions, minimum_interval=0)

    assert await worker.deliver_batch() == 1
    async with outbox_sessions() as session:
        notification = await session.get(Notification, notification_id)
        user = await session.scalar(select(User).where(User.telegram_id == 42))
        assert notification is not None
        assert notification.status == "blocked"
        assert user is not None
        assert user.blocked is True
        assert user.notifications_enabled is False


@pytest.mark.asyncio
async def test_worker_sends_review_cards_with_moderation_buttons(
    outbox_sessions: async_sessionmaker[AsyncSession],
) -> None:
    async with outbox_sessions() as session:
        async with session.begin():
            session.add(
                Notification(
                    telegram_id=123,
                    kind="story_review",
                    payload=json.dumps(
                        {"story_id": 7, "title": "<unsafe>", "body": "Story"}
                    ),
                )
            )
    bot = FakeBot()
    worker = NotificationWorker(bot, outbox_sessions, minimum_interval=0)

    assert await worker.deliver_batch() == 1
    assert bot.sent[0][0] == 123
    assert bot.sent[0][2] is None
    assert "<unsafe>" in bot.sent[0][1]
    assert bot.markups[0].inline_keyboard[0][0].callback_data == "mod:approve:7"


@pytest.mark.asyncio
async def test_worker_routes_idempotent_announcements_to_the_configured_channel(
    outbox_sessions: async_sessionmaker[AsyncSession],
) -> None:
    async with outbox_sessions() as session:
        async with session.begin():
            session.add(
                Notification(
                    telegram_id=0,
                    kind="channel_announcement",
                    payload="Contest started",
                )
            )
    bot = FakeBot()
    runtime = SimpleNamespace(settings=SimpleNamespace(channel_id="@voqea_test"))
    worker = NotificationWorker(
        bot,
        outbox_sessions,
        minimum_interval=0,
        database=runtime,
    )

    assert await worker.deliver_batch() == 1
    assert bot.sent == [("@voqea_test", "Contest started", None)]


@pytest.mark.asyncio
async def test_worker_recovers_stale_processing_notification(
    outbox_sessions: async_sessionmaker[AsyncSession],
) -> None:
    notification_id = await add_notification(outbox_sessions)
    async with outbox_sessions() as session:
        notification = await session.get(Notification, notification_id)
        assert notification is not None
        notification.status = "processing"
        notification.attempts = 1
        notification.locked_at = datetime.now(UTC) - timedelta(minutes=10)
        await session.commit()

    worker = NotificationWorker(
        FakeBot(),
        outbox_sessions,
        minimum_interval=0,
        lock_timeout_seconds=60,
    )
    claimed = await worker.claim_batch()
    assert len(claimed) == 1
    assert claimed[0].id == notification_id
    assert claimed[0].attempts == 2


def test_split_message_preserves_text_and_limits_each_part() -> None:
    payload = "a" * 4095 + "\n" + "b" * 4096
    parts = split_message(payload)

    assert "".join(parts) == payload
    assert all(len(part) <= 4096 for part in parts)
