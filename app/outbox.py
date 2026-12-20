import asyncio
import importlib
import json
import logging
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from aiogram import Bot
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramForbiddenError,
    TelegramRetryAfter,
)
from sqlalchemy import and_, or_, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models import Notification, Story, User

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class NotificationDelivery:
    id: int
    telegram_id: int
    kind: str
    payload: str
    attempts: int


class NotificationWorker:
    def __init__(
        self,
        bot: Bot,
        sessions: async_sessionmaker[AsyncSession],
        *,
        poll_interval: float = 1.0,
        minimum_interval: float = 1 / 25,
        max_attempts: int = 8,
        base_backoff_seconds: int = 5,
        max_backoff_seconds: int = 3600,
        lock_timeout_seconds: int = 300,
        database: Any | None = None,
    ) -> None:
        self.bot = bot
        self.sessions = sessions
        self.poll_interval = poll_interval
        self.minimum_interval = minimum_interval
        self.max_attempts = max_attempts
        self.base_backoff_seconds = base_backoff_seconds
        self.max_backoff_seconds = max_backoff_seconds
        self.lock_timeout_seconds = lock_timeout_seconds
        self.database = database
        self._last_send_at = 0.0

    async def claim_batch(self, limit: int = 50) -> list[NotificationDelivery]:
        now = datetime.now(UTC)
        stale_before = now - timedelta(seconds=self.lock_timeout_seconds)
        eligible = or_(
            and_(
                Notification.status.in_(("pending", "retry")),
                Notification.available_at <= now,
                Notification.attempts < self.max_attempts,
            ),
            and_(
                Notification.status == "processing",
                Notification.locked_at <= stale_before,
                Notification.attempts < self.max_attempts,
            ),
        )
        async with self.sessions() as session:
            async with session.begin():
                exhausted = (
                    await session.scalars(
                        select(Notification)
                        .where(
                            Notification.status == "processing",
                            Notification.locked_at <= stale_before,
                            Notification.attempts >= self.max_attempts,
                        )
                        .with_for_update(skip_locked=True)
                    )
                ).all()
                for notification in exhausted:
                    notification.status = "failed"
                    notification.locked_at = None
                    if notification.kind == "publish_story":
                        try:
                            story_id = int(
                                json.loads(notification.payload)["story_id"]
                            )
                        except (
                            KeyError,
                            TypeError,
                            ValueError,
                            json.JSONDecodeError,
                        ):
                            logger.exception(
                                "Invalid publication payload for notification %s",
                                notification.id,
                            )
                        else:
                            await session.execute(
                                update(Story)
                                .where(
                                    Story.id == story_id,
                                    Story.status == "processing",
                                )
                                .values(status="pending")
                            )
                rows = (
                    await session.execute(
                        select(Notification)
                        .where(eligible)
                        .order_by(Notification.available_at, Notification.id)
                        .limit(limit)
                        .with_for_update(skip_locked=True)
                    )
                ).scalars().all()
                deliveries: list[NotificationDelivery] = []
                for notification in rows:
                    notification.status = "processing"
                    notification.locked_at = now
                    notification.attempts += 1
                    deliveries.append(
                        NotificationDelivery(
                            id=notification.id,
                            telegram_id=notification.telegram_id,
                            kind=notification.kind,
                            payload=notification.payload,
                            attempts=notification.attempts,
                        )
                    )
            return deliveries

    async def deliver_batch(self, limit: int = 50) -> int:
        deliveries = await self.claim_batch(limit)
        for delivery in deliveries:
            try:
                await self._send(delivery)
            except TelegramForbiddenError:
                if delivery.kind == "publish_story":
                    logger.exception(
                        "Telegram denied publication for notification %s",
                        delivery.id,
                    )
                    await self._schedule_retry(delivery)
                else:
                    logger.info(
                        "Bot was blocked by Telegram user %s", delivery.telegram_id
                    )
                    await self._mark_blocked(delivery)
            except TelegramRetryAfter as exc:
                logger.warning(
                    "Telegram rate limit for notification %s; retrying after %s seconds",
                    delivery.id,
                    exc.retry_after,
                )
                await self._schedule_retry(delivery, float(exc.retry_after))
            except TelegramAPIError:
                logger.exception("Telegram API failed for notification %s", delivery.id)
                await self._schedule_retry(delivery)
            except Exception:
                logger.exception(
                    "Unexpected notification delivery failure for %s", delivery.id
                )
                await self._schedule_retry(delivery)
            else:
                await self._mark_delivered(delivery.id)
        return len(deliveries)

    async def run(self) -> None:
        while True:
            try:
                count = await self.deliver_batch()
            except SQLAlchemyError:
                logger.exception("Could not claim or update notification outbox records")
                count = 0
            if count == 0:
                await asyncio.sleep(self.poll_interval)

    async def _send(self, delivery: NotificationDelivery) -> None:
        if delivery.kind == "publish_story":
            await self._respect_rate_limit()
            if self.database is None:
                raise RuntimeError("Story publication requires a database runtime")
            data = json.loads(delivery.payload)
            story_id = int(data["story_id"])
            destination = str(data.get("destination", "both"))
            publisher = importlib.import_module("app.handlers").publish_claimed_story
            await publisher(story_id, self.database, self.bot, destination)
            await self.database.queue_notification(
                delivery.telegram_id,
                "story_approved",
                (
                    f"✅ Hikoyangiz #{story_id} kanalga joylandi."
                    if destination == "channel"
                    else f"✅ Hikoyangiz #{story_id} kanal va Mini Appga joylandi."
                    if destination == "both"
                    else f"✅ Hikoyangiz #{story_id} Mini Appga joylandi."
                ),
                idempotency_key=f"story-approved-{story_id}",
            )
            return
        if delivery.kind == "channel_announcement":
            settings = getattr(self.database, "settings", None)
            if settings is None:
                raise RuntimeError("Channel announcement requires runtime settings")
            for part in split_message(delivery.payload):
                await self._respect_rate_limit()
                await self.bot.send_message(
                    settings.channel_id,
                    part,
                    parse_mode=None,
                )
            return
        if delivery.kind == "story_review":
            await self._send_review_card(delivery)
            return
        for part in split_message(delivery.payload):
            await self._respect_rate_limit()
            await self.bot.send_message(
                delivery.telegram_id,
                part,
                parse_mode=None,
            )

    async def _respect_rate_limit(self) -> None:
        elapsed = time.monotonic() - self._last_send_at
        if elapsed < self.minimum_interval:
            await asyncio.sleep(self.minimum_interval - elapsed)
        self._last_send_at = time.monotonic()

    async def _send_review_card(self, delivery: NotificationDelivery) -> None:
        data = json.loads(delivery.payload)
        story_id = int(data["story_id"])
        title = str(data["title"])
        body = str(data["body"])
        keyboard = importlib.import_module("app.keyboards").moderation_keyboard
        await self._respect_rate_limit()
        await self.bot.send_message(
            delivery.telegram_id,
            f"New VOQEA story #{story_id}\nTitle: {title}\n\n{body}",
            reply_markup=keyboard(story_id),
            parse_mode=None,
        )

    async def _mark_delivered(self, notification_id: int) -> None:
        async with self.sessions() as session:
            async with session.begin():
                await session.execute(
                    update(Notification)
                    .where(
                        Notification.id == notification_id,
                        Notification.status == "processing",
                    )
                    .values(
                        delivered=True,
                        status="delivered",
                        locked_at=None,
                    )
                )

    async def _mark_blocked(self, delivery: NotificationDelivery) -> None:
        async with self.sessions() as session:
            async with session.begin():
                await session.execute(
                    update(Notification)
                    .where(
                        Notification.id == delivery.id,
                        Notification.status == "processing",
                    )
                    .values(status="blocked", locked_at=None)
                )
                await session.execute(
                    update(User)
                    .where(User.telegram_id == delivery.telegram_id)
                    .values(blocked=True, notifications_enabled=False)
                )

    async def _schedule_retry(
        self,
        delivery: NotificationDelivery,
        retry_after: float | None = None,
    ) -> None:
        if delivery.attempts >= self.max_attempts:
            async with self.sessions() as session:
                async with session.begin():
                    await session.execute(
                        update(Notification)
                        .where(
                            Notification.id == delivery.id,
                            Notification.status == "processing",
                        )
                        .values(status="failed", locked_at=None)
                    )
                    if delivery.kind == "publish_story":
                        try:
                            story_id = int(json.loads(delivery.payload)["story_id"])
                        except (KeyError, TypeError, ValueError, json.JSONDecodeError):
                            logger.exception(
                                "Invalid publication payload for notification %s",
                                delivery.id,
                            )
                        else:
                            await session.execute(
                                update(Story)
                                .where(
                                    Story.id == story_id,
                                    Story.status == "processing",
                                )
                                .values(status="pending")
                            )
            return

        backoff = min(
            self.base_backoff_seconds * (2 ** (delivery.attempts - 1)),
            self.max_backoff_seconds,
        )
        delay = max(backoff, retry_after or 0)
        async with self.sessions() as session:
            async with session.begin():
                await session.execute(
                    update(Notification)
                    .where(
                        Notification.id == delivery.id,
                        Notification.status == "processing",
                    )
                    .values(
                        status="retry",
                        available_at=datetime.now(UTC) + timedelta(seconds=delay),
                        locked_at=None,
                    )
                )


def split_message(payload: str, limit: int = 4096) -> list[str]:
    if limit < 1:
        raise ValueError("Message limit must be positive")
    if not payload:
        raise ValueError("Notification payload cannot be empty")
    parts: list[str] = []
    remaining = payload
    while len(remaining) > limit:
        split_at = remaining.rfind("\n", 0, limit + 1)
        if split_at <= 0:
            split_at = limit
        else:
            split_at += 1
        parts.append(remaining[:split_at])
        remaining = remaining[split_at:]
    if remaining:
        parts.append(remaining)
    return parts
