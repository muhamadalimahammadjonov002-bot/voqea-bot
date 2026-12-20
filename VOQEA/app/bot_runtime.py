import importlib
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware, Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ChatMemberStatus, ParseMode
from aiogram.exceptions import TelegramAPIError
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import TelegramObject

from app.config import Settings

logger = logging.getLogger(__name__)


class DbMiddleware(BaseMiddleware):
    def __init__(self, db: Any) -> None:
        self.db = db

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        data["db"] = self.db
        data["settings"] = self.db.settings
        return await handler(event, data)


class ChannelMembershipUnavailable(RuntimeError):
    pass


def build_bot_runtime(settings: Settings, db: Any) -> tuple[Bot, Dispatcher]:
    db.settings = settings
    bot = Bot(
        settings.bot_token.get_secret_value(),
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    dispatcher = Dispatcher(storage=MemoryStorage())
    dispatcher["db"] = db
    dispatcher["settings"] = settings
    dispatcher.update.middleware(DbMiddleware(db))
    dispatcher.include_router(importlib.import_module("app.handlers").router)
    return bot, dispatcher


def membership_verifier(
    bot: Bot, channel_id: str
) -> Callable[[int], Awaitable[bool]]:
    async def verify(telegram_id: int) -> bool:
        try:
            member = await bot.get_chat_member(channel_id, telegram_id)
        except TelegramAPIError as exc:
            logger.exception(
                "Could not verify channel membership for Telegram user %s",
                telegram_id,
            )
            raise ChannelMembershipUnavailable(
                "Telegram channel membership check failed"
            ) from exc
        return member.status in {
            ChatMemberStatus.CREATOR,
            ChatMemberStatus.ADMINISTRATOR,
            ChatMemberStatus.MEMBER,
        } or (member.status == ChatMemberStatus.RESTRICTED and member.is_member)

    return verify
