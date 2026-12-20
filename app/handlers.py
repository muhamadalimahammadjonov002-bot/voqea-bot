from aiogram import Router, F
from html import escape
import logging
import hashlib
from datetime import datetime, timedelta, timezone
from urllib.parse import quote
from aiogram.filters import CommandStart, Command, StateFilter
from aiogram.enums import ChatMemberStatus
from aiogram.exceptions import TelegramAPIError
from sqlalchemy.exc import SQLAlchemyError
from aiogram.fsm.context import FSMContext
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    WebAppInfo,
)
from app.i18n import tr
from app.keyboards import (
    admin_keyboard,
    category_keyboard,
    contest_duration_keyboard,
    language_keyboard,
    main_menu,
    moderation_keyboard,
    invite_keyboard,
    notification_keyboard,
    vote_keyboard,
)
from app.moderation import is_moderation_blocked
from app.states import AdminAction, AdminContest, SubmitStory

router = Router()
logger = logging.getLogger(__name__)
VALID_CATEGORIES = {"real", "history", "funny", "fiction"}


async def _qualify_referral_after_action(db, bot, telegram_id: int) -> None:
    settings = db.settings
    if settings is None:
        raise RuntimeError("Database settings must be initialized before referral checks")
    try:
        member = await bot.get_chat_member(settings.channel_id, telegram_id)
    except TelegramAPIError:
        logger.exception("Could not verify referral subscription for user %s", telegram_id)
        return
    is_member = member.status in {
        ChatMemberStatus.CREATOR,
        ChatMemberStatus.ADMINISTRATOR,
        ChatMemberStatus.MEMBER,
    } or (member.status == ChatMemberStatus.RESTRICTED and member.is_member)
    if is_member:
        try:
            await db.qualify_referral_for_action(telegram_id)
        except SQLAlchemyError:
            logger.exception(
                "Could not qualify referral for Telegram user %s",
                telegram_id,
            )


def channel_text(
    story,
    content: str,
    part_number: int = 1,
    part_count: int = 1,
) -> str:
    if not content:
        raise ValueError(f"Story #{story.id} has no text")
    header = f"<b>VOQEA #{story.id}</b>\n📂 {escape(story.category)}"
    if part_count > 1:
        header += f"\n📄 {part_number}/{part_count}"
    return f"{header}\n\n{escape(content)}"


def _escaped_content_chunks(content: str, maximum_length: int) -> list[str]:
    chunks: list[str] = []
    current: list[str] = []
    current_length = 0
    for character in content:
        escaped_character = escape(character)
        if current and current_length + len(escaped_character) > maximum_length:
            chunks.append("".join(current))
            current = []
            current_length = 0
        current.append(character)
        current_length += len(escaped_character)
    if current:
        chunks.append("".join(current))
    return chunks


def channel_pages(
    story,
    content: str,
    first_limit: int,
    continuation_limit: int = 4096,
) -> list[str]:
    header_length = len(f"<b>VOQEA #{story.id}</b>\n📂 {escape(story.category)}")
    first_capacity = first_limit - header_length - 100
    continued_capacity = continuation_limit - header_length - 100
    if first_capacity < 1 or continued_capacity < 1:
        raise ValueError("Telegram message limit is too small for a VOQEA story header")
    first_chunk = _escaped_content_chunks(content, first_capacity)
    if not first_chunk:
        raise ValueError(f"Story #{story.id} has no text")
    chunks = first_chunk[:1]
    remainder = content[len(chunks[0]) :]
    if remainder:
        chunks.extend(_escaped_content_chunks(remainder, continued_capacity))
    pages = [
        channel_text(story, chunk, index, len(chunks))
        for index, chunk in enumerate(chunks, start=1)
    ]
    if len(pages[0]) > first_limit or any(
        len(page) > continuation_limit for page in pages[1:]
    ):
        raise ValueError("Story content exceeds Telegram message limits after escaping")
    return pages

async def publish_claimed_story(
    story_id: int,
    db,
    bot,
    destination: str = "both",
):
    story = await db.get_story(story_id)
    if not story:
        raise RuntimeError(f"Story #{story_id} not found")
    content = story.caption if story.content_type != "text" and story.caption else story.text
    if not content:
        raise ValueError(f"Story #{story_id} has no text")
    is_media = story.content_type != "text"
    pages = channel_pages(
        story,
        content,
        1024 if is_media else 4096,
    )
    try:
        if story.content_type == "text":
            sent = await bot.send_message(
                db.settings.channel_id,
                pages[0],
                reply_markup=vote_keyboard(story_id),
            )
        else:
            method = {
                "photo": bot.send_photo,
                "video": bot.send_video,
                "voice": bot.send_voice,
                "audio": bot.send_audio,
                "document": bot.send_document,
                "animation": bot.send_animation,
            }.get(story.content_type)
            if method is None:
                raise ValueError("Unsupported media type")
            sent = await method(
                db.settings.channel_id,
                story.file_id,
                caption=pages[0],
                reply_markup=vote_keyboard(story_id),
            )
        for page in pages[1:]:
            await bot.send_message(db.settings.channel_id, page)
        channel_username = db.settings.channel_id.lstrip("@")
        if db.settings.channel_id.startswith("@"):
            share_url = (
                "https://t.me/share/url?"
                f"url=https://t.me/{channel_username}/{sent.message_id}"
            )
            try:
                await bot.edit_message_reply_markup(
                    chat_id=db.settings.channel_id,
                    message_id=sent.message_id,
                    reply_markup=vote_keyboard(story_id, share_url=share_url),
                )
            except Exception:
                logger.exception("Could not add share button to story #%s", story_id)
    except Exception:
        await db.set_story_status(story_id, "processing")
        raise

    try:
        await db.set_story_status(
            story_id,
            "approved",
            sent.message_id,
            publication_destination=destination,
        )
    except Exception:
        try:
            await bot.delete_message(db.settings.channel_id, sent.message_id)
        except Exception:
            logger.exception("Could not delete channel post for story #%s", story_id)
        await db.set_story_status(story_id, "processing")
        raise
    return story, sent

def profile_text(profile: dict, lang: str) -> str:
    return tr(lang, "profile_text").format(
        total=profile["total"],
        approved=profile["approved"],
        pending=profile["pending"],
        rejected=profile["rejected"],
        score=profile["score"],
        referrals=profile["referrals"],
        referral_points=profile["referral_points"],
        contest_points=profile["contest_points"],
        total_points=profile["total_points"],
        streak=profile["streak"],
        level=referral_level(profile["referrals"]),
    )

async def queue_notification(db, telegram_id: int, kind: str, payload: str):
    await db.queue_notification(telegram_id, kind, payload)

async def queue_broadcast(db, kind: str, payload: str):
    await db.queue_broadcast(kind, payload)

async def queue_contest_winners(db, contest_id: int):
    entries = await db.get_leaderboard(limit=3, contest_id=contest_id)
    for rank, (story, score) in enumerate(entries, start=1):
        await queue_notification(
            db,
            story.telegram_id,
            "contest_winner",
            f"🏆 Contest #{contest_id} natijasida {rank}-o‘rinni egalladingiz! "
            f"Ball: {score}",
        )

def referral_level(referrals: int) -> str:
    if referrals >= 100:
        return "Legend"
    if referrals >= 50:
        return "Ambassador"
    if referrals >= 25:
        return "Champion"
    if referrals >= 10:
        return "Organizer"
    if referrals >= 3:
        return "Active"
    return "New"

async def pending_text(db, lang: str) -> str:
    stories = await db.pending_stories()
    if not stories:
        return tr(lang, "pending_empty")
    return "\n".join(
        f"#{story.id} | {story.category} | {story.content_type}"
        for story in stories
    )

async def stats_text(db, lang: str) -> str:
    stats = await db.get_admin_stats()
    return tr(lang, "admin_stats").format(**stats)

def parse_admin_datetime(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace(" ", "T"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed

async def moderation_history_text(db) -> str:
    actions = await db.get_moderation_history()
    if not actions:
        return "Moderatsiya tarixi bo‘sh."
    return "\n".join(
        f"#{action.story_id} | {action.action} | admin={action.admin_id}"
        f"{' | ' + action.reason if action.reason else ''}"
        for action in actions
    )

async def contest_summary(db, lang: str) -> str:
    contest = await db.get_active_contest()
    if not contest:
        return tr(lang, "contest_none")
    return tr(lang, "contest_active").format(title=contest.title)

async def leaderboard_text(db, lang: str, contest_id: int | None = None) -> str:
    entries = await db.get_leaderboard(limit=10, contest_id=contest_id)
    if not entries:
        return tr(lang, "rating_empty")
    lines = [tr(lang, "rating_header")]
    for index, (story, score) in enumerate(entries, start=1):
        lines.append(f"{index}. #{story.id} — {score} ⭐")
    return "\n".join(lines)

def get_content(message: Message):
    if message.text:
        return "text", message.text, None, None
    if message.photo:
        return "photo", None, message.photo[-1].file_id, message.caption
    if message.video:
        return "video", None, message.video.file_id, message.caption
    if message.voice:
        return "voice", None, message.voice.file_id, message.caption
    if message.audio:
        return "audio", None, message.audio.file_id, message.caption
    if message.document:
        return "document", None, message.document.file_id, message.caption
    if message.animation:
        return "animation", None, message.animation.file_id, message.caption
    return None, None, None, None

@router.message(CommandStart())
async def start(message: Message, state: FSMContext, db, bot):
    await state.clear()
    created = await db.upsert_user(message.from_user.id, message.from_user.username)
    await db.update_streak(message.from_user.id)
    if created and message.text:
        parts = message.text.split(maxsplit=1)
        if len(parts) == 2 and parts[1].startswith("ref_"):
            try:
                referrer_id = int(parts[1][4:])
            except ValueError:
                referrer_id = 0
            if referrer_id:
                registered = await db.register_referral(
                    referrer_id, message.from_user.id
                )
                if not registered:
                    await message.answer("🌍 " + "Tilni tanlang / Выберите язык / Choose language:", reply_markup=language_keyboard())
                    return
    await message.answer("🌍 " + "Tilni tanlang / Выберите язык / Choose language:", reply_markup=language_keyboard())

@router.callback_query(F.data.startswith("lang:"))
async def set_lang(call: CallbackQuery, db):
    lang = call.data.split(":")[1]
    if lang not in ("uz", "ru", "en"):
        await call.answer()
        return
    await db.set_language(call.from_user.id, lang)
    await call.message.answer(
        tr(lang, "welcome"),
        reply_markup=main_menu(lang, db.settings.telegram_webhook_url),
    )
    await call.answer()

@router.message(Command("profile"))
async def profile(message: Message, db):
    lang = await db.get_language(message.from_user.id)
    user_profile = await db.get_user_profile(message.from_user.id)
    await message.answer(profile_text(user_profile, lang))

@router.message(Command("notifications"))
async def notification_settings(message: Message, db):
    lang = await db.get_language(message.from_user.id)
    enabled = await db.notifications_enabled(message.from_user.id)
    await message.answer(
        tr(lang, "notifications_status").format(
            status=tr(lang, "notifications_on" if enabled else "notifications_off")
        ),
        reply_markup=notification_keyboard(lang),
    )

@router.message(Command("notify_on"))
async def notify_on(message: Message, db):
    await db.set_notifications_enabled(message.from_user.id, True)
    await message.answer(tr(await db.get_language(message.from_user.id), "notifications_enabled"))

@router.message(Command("notify_off"))
async def notify_off(message: Message, db):
    await db.set_notifications_enabled(message.from_user.id, False)
    await message.answer(tr(await db.get_language(message.from_user.id), "notifications_disabled"))

@router.message(Command("invite"))
async def invite(message: Message, db, bot):
    lang = await db.get_language(message.from_user.id)
    me = await bot.get_me()
    invite_url = f"https://t.me/{me.username}?start=ref_{message.from_user.id}"
    share_url = (
        "https://t.me/share/url?"
        f"url={quote(invite_url, safe='')}&text={quote(tr(lang, 'invite_share_text'), safe='')}"
    )
    profile = await db.get_user_profile(message.from_user.id)
    text = tr(lang, "invite_text").format(
        referrals=profile["referrals"],
        points=profile["referral_points"],
        link=invite_url,
    )
    await message.answer(text, reply_markup=invite_keyboard(share_url, lang))

@router.message(Command("language"))
async def change_language(message: Message):
    await message.answer("🌍 Tilni tanlang / Выберите язык / Choose language:", reply_markup=language_keyboard())

@router.message(Command("cancel"))
async def cancel(message: Message, state: FSMContext, db):
    await state.clear()
    lang = await db.get_language(message.from_user.id)
    await message.answer(
        tr(lang, "cancelled"),
        reply_markup=main_menu(lang, db.settings.telegram_webhook_url),
    )

@router.message(Command("admin"))
async def admin(message: Message, db):
    if message.from_user.id not in db.settings.admin_ids:
        await message.answer(tr(await db.get_language(message.from_user.id), "admin_only"))
        return
    await message.answer(tr(await db.get_language(message.from_user.id), "admin_panel"), reply_markup=admin_keyboard())

@router.message(Command("pending"))
async def pending(message: Message, db):
    if message.from_user.id not in db.settings.admin_ids:
        await message.answer(tr(await db.get_language(message.from_user.id), "admin_only"))
        return
    lang = await db.get_language(message.from_user.id)
    await message.answer(await pending_text(db, lang))

@router.message(Command("resend_review"))
async def resend_review(message: Message, db):
    if message.from_user.id not in db.settings.admin_ids:
        await message.answer(tr(await db.get_language(message.from_user.id), "admin_only"))
        return
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) != 2 or not parts[1].isdigit():
        await message.answer("Foydalanish: /resend_review <story_id>")
        return
    story_id = int(parts[1])
    story = await db.get_story(story_id)
    if story is None or story.status != "pending":
        await message.answer("Kutilayotgan hikoya topilmadi.")
        return
    title = story.title or ""
    content = (story.body or story.text or story.caption or "")[:3500]
    await message.answer(
        f"New VOQEA story #{story.id}\nTitle: {title}\n\n{content}",
        reply_markup=moderation_keyboard(story.id),
        parse_mode=None,
    )

@router.message(Command("stats"))
async def stats(message: Message, db):
    if message.from_user.id not in db.settings.admin_ids:
        await message.answer(tr(await db.get_language(message.from_user.id), "admin_only"))
        return
    lang = await db.get_language(message.from_user.id)
    await message.answer(await stats_text(db, lang))

@router.message(Command("moderation_history"))
async def moderation_history(message: Message, db):
    if message.from_user.id not in db.settings.admin_ids:
        await message.answer(tr(await db.get_language(message.from_user.id), "admin_only"))
        return
    await message.answer(await moderation_history_text(db))

@router.message(Command("block"))
async def block_user(message: Message, db):
    if message.from_user.id not in db.settings.admin_ids:
        await message.answer(tr(await db.get_language(message.from_user.id), "admin_only"))
        return
    parts = message.text.split()
    if len(parts) != 2:
        await message.answer("Foydalanish: /block <telegram_id>")
        return
    try:
        user_id = int(parts[1])
    except ValueError:
        await message.answer("Telegram ID raqam bo‘lishi kerak.")
        return
    await db.set_user_blocked(user_id, True)
    await message.answer(f"Foydalanuvchi {user_id} bloklandi.")

@router.message(Command("unblock"))
async def unblock_user(message: Message, db):
    if message.from_user.id not in db.settings.admin_ids:
        await message.answer(tr(await db.get_language(message.from_user.id), "admin_only"))
        return
    parts = message.text.split()
    if len(parts) != 2:
        await message.answer("Foydalanish: /unblock <telegram_id>")
        return
    try:
        user_id = int(parts[1])
    except ValueError:
        await message.answer("Telegram ID raqam bo‘lishi kerak.")
        return
    await db.set_user_blocked(user_id, False)
    await message.answer(f"Foydalanuvchi {user_id} blokdan chiqarildi.")

@router.message(Command("reject"))
async def reject_story(message: Message, db, bot):
    if message.from_user.id not in db.settings.admin_ids:
        await message.answer(tr(await db.get_language(message.from_user.id), "admin_only"))
        return
    parts = message.text.split(maxsplit=2)
    if len(parts) < 3:
        await message.answer("Foydalanish: /reject <story_id> <sabab>")
        return
    try:
        story_id = int(parts[1])
    except ValueError:
        await message.answer("Story ID raqam bo‘lishi kerak.")
        return
    reason = parts[2].strip()
    if not await db.claim_story(story_id):
        await message.answer("Bu hikoya allaqachon ko‘rib chiqilgan.")
        return
    story = await db.get_story(story_id)
    if not story:
        await message.answer("Hikoya topilmadi.")
        return
    await db.set_story_status(story_id, "rejected", reason=reason)
    await db.record_moderation(story_id, message.from_user.id, "reject", reason)
    await queue_notification(
        db,
        story.telegram_id,
        "story_rejected",
        f"❌ Hikoyangiz #{story_id} rad etildi.\nSabab: {reason}",
    )
    await message.answer(f"❌ #{story_id} rad etildi.")

@router.message(Command("contest_setup"))
async def contest_setup(message: Message, db):
    if message.from_user.id not in db.settings.admin_ids:
        await message.answer(tr(await db.get_language(message.from_user.id), "admin_only"))
        return
    parts = message.text.split()
    if len(parts) != 6:
        await message.answer(
            "Foydalanish: /contest_setup YYYY-MM-DD HH:MM YYYY-MM-DD HH:MM &lt;prize&gt;"
        )
        return
    try:
        starts_at = datetime.fromisoformat(f"{parts[1]}T{parts[2]}").replace(tzinfo=timezone.utc)
        ends_at = datetime.fromisoformat(f"{parts[3]}T{parts[4]}").replace(tzinfo=timezone.utc)
        prize_pool = int(parts[5])
    except ValueError:
        await message.answer("Sana yoki sovrin qiymati noto‘g‘ri.")
        return
    contest = await db.schedule_contest(
        db.settings.contest_title,
        message.from_user.id,
        starts_at,
        ends_at,
        prize_pool,
    )
    if not contest:
        await message.answer("Faol yoki rejalashtirilgan contest mavjud.")
        return
    await message.answer(
        f"Contest rejalashtirildi:\n"
        f"Boshlanish: {starts_at.isoformat()}\n"
        f"Tugash: {ends_at.isoformat()}\n"
        f"Sovrin: ${prize_pool}"
    )

@router.message(Command("contest_start"))
async def contest_start(message: Message, db):
    if message.from_user.id not in db.settings.admin_ids:
        await message.answer(tr(await db.get_language(message.from_user.id), "admin_only"))
        return
    contest = await db.start_contest(db.settings.contest_title, message.from_user.id)
    await queue_broadcast(
        db,
        "contest_started",
        f"🏆 Contest boshlandi: {contest.title}",
    )
    await message.answer(tr(await db.get_language(message.from_user.id), "contest_started").format(title=contest.title))

@router.message(Command("contest_end"))
async def contest_end(message: Message, db, bot):
    if message.from_user.id not in db.settings.admin_ids:
        await message.answer(tr(await db.get_language(message.from_user.id), "admin_only"))
        return
    lang = await db.get_language(message.from_user.id)
    contest = await db.end_contest()
    if not contest:
        await message.answer(tr(lang, "contest_none"))
        return
    entries = await db.get_leaderboard(limit=10, contest_id=contest.id)
    lines = [tr(lang, "contest_ended").format(title=contest.title)]
    if entries:
        lines.append(tr(lang, "rating_header"))
        lines.extend(f"{index}. #{story.id} — {score} ⭐" for index, (story, score) in enumerate(entries, 1))
    else:
        lines.append(tr(lang, "rating_empty"))
    summary = "\n".join(lines)
    await queue_broadcast(
        db,
        "contest_ended",
        f"🏁 Contest yakunlandi: {contest.title}\n\n{summary}",
    )
    await queue_contest_winners(db, contest.id)
    await message.answer(summary)
    await bot.send_message(db.settings.channel_id, summary)

@router.message(F.text, StateFilter(None))
async def menu_text(message: Message, state: FSMContext, db, bot):
    lang = await db.get_language(message.from_user.id)
    text = message.text
    if text in {"VOQEA", "VOQEA Mini App"}:
        web_app_url = db.settings.telegram_webhook_url
        if web_app_url:
            await message.answer(
                "VOQEA Mini Appni ochish:",
                reply_markup=InlineKeyboardMarkup(
                    inline_keyboard=[[
                        InlineKeyboardButton(
                            text="VOQEA Mini Appni ochish",
                            web_app=WebAppInfo(url=web_app_url.rstrip("/")),
                        )
                    ]]
                ),
            )
        else:
            await message.answer("Mini App URL production serverda sozlanmagan.")
    elif text == tr(lang, "send_story"):
        await state.set_state(SubmitStory.choosing_category)
        await message.answer(tr(lang, "choose_category"), reply_markup=category_keyboard(lang))
    elif text == tr(lang, "contest"):
        await message.answer(await contest_summary(db, lang))
    elif text == tr(lang, "rating"):
        await message.answer(await leaderboard_text(db, lang))
    elif text == tr(lang, "rules"):
        await message.answer(tr(lang, "rules_text"))
    elif text == tr(lang, "my_stories"):
        stories = await db.get_user_stories(message.from_user.id)
        if not stories:
            await message.answer(tr(lang, "empty"))
            return
        status_key = {"pending": "status_pending", "approved": "status_approved", "rejected": "status_rejected"}
        lines = [f"#{x.id} — {tr(lang, status_key.get(x.status, 'status_pending'))}" for x in stories]
        await message.answer("\n".join(lines))
    elif text == tr(lang, "profile"):
        await message.answer(profile_text(await db.get_user_profile(message.from_user.id), lang))
    elif text == tr(lang, "invite"):
        await invite(message, db, bot)
    elif text == tr(lang, "notifications"):
        await notification_settings(message, db)

@router.callback_query(F.data.startswith("admin:"))
async def admin_callback(call: CallbackQuery, state: FSMContext, db, bot):
    if call.from_user.id not in db.settings.admin_ids:
        await call.answer("Adminlar uchun.", show_alert=True)
        return
    action = call.data.split(":")[1]
    lang = await db.get_language(call.from_user.id)
    if action == "pending":
        await call.message.answer(await pending_text(db, lang))
    elif action == "stats":
        await call.message.answer(await stats_text(db, lang))
    elif action == "history":
        await call.message.answer(await moderation_history_text(db))
    elif action == "start_contest":
        contest = await db.start_contest(db.settings.contest_title, call.from_user.id)
        await queue_broadcast(
            db,
            "contest_started",
            f"🏆 Contest boshlandi: {contest.title}",
        )
        await call.message.answer(tr(lang, "contest_started").format(title=contest.title))
    elif action == "setup_contest":
        await call.message.answer(
            "Contest davomiyligini tanlang:",
            reply_markup=contest_duration_keyboard(),
        )
    elif action == "block":
        await state.set_state(AdminAction.waiting_block_id)
        await call.message.answer("Bloklanadigan Telegram ID ni yuboring:")
    elif action == "unblock":
        await state.set_state(AdminAction.waiting_unblock_id)
        await call.message.answer("Blokdan chiqariladigan Telegram ID ni yuboring:")
    elif action == "reject":
        await state.set_state(AdminAction.waiting_reject)
        await call.message.answer("Rad etish uchun: <story_id> <sabab>")
    elif action == "end_contest":
        contest = await db.end_contest()
        if not contest:
            await call.message.answer(tr(lang, "contest_none"))
        else:
            entries = await db.get_leaderboard(limit=10, contest_id=contest.id)
            lines = [tr(lang, "contest_ended").format(title=contest.title)]
            lines.extend(
                f"{index}. #{story.id} — {score} ⭐"
                for index, (story, score) in enumerate(entries, 1)
            )
            summary = "\n".join(lines)
            await queue_broadcast(
                db,
                "contest_ended",
                f"🏁 Contest yakunlandi: {contest.title}\n\n{summary}",
            )
            await queue_contest_winners(db, contest.id)
            await call.message.answer(summary)
            await bot.send_message(db.settings.channel_id, summary)
    await call.answer()

@router.callback_query(F.data.startswith("notify:"))
async def notification_callback(call: CallbackQuery, db):
    lang = await db.get_language(call.from_user.id)
    if call.data == "notify:on":
        await db.set_notifications_enabled(call.from_user.id, True)
        await call.answer(tr(lang, "notifications_enabled"))
    elif call.data == "notify:off":
        await db.set_notifications_enabled(call.from_user.id, False)
        await call.answer(tr(lang, "notifications_disabled"))
    else:
        await call.answer("Noto‘g‘ri sozlama.", show_alert=True)
        return
    await call.message.edit_reply_markup(reply_markup=notification_keyboard(lang))

@router.callback_query(F.data.startswith("contest:"))
async def contest_callback(call: CallbackQuery, state: FSMContext, db):
    if call.from_user.id not in db.settings.admin_ids:
        await call.answer("Adminlar uchun.", show_alert=True)
        return
    parts = call.data.split(":")
    if parts[1] == "custom" and len(parts) == 2:
        await state.set_state(AdminContest.waiting_start)
        await call.message.answer(
            "Contest boshlanish sanasini yuboring:\n"
            "Format: YYYY-MM-DD HH:MM"
        )
        await call.answer()
        return
    if len(parts) != 3:
        await call.answer("Noto‘g‘ri contest sozlamasi.", show_alert=True)
        return
    if parts[1] == "days":
        try:
            days = int(parts[2])
        except ValueError:
            await call.answer("Noto‘g‘ri kun.", show_alert=True)
            return
        if days not in {1, 3, 7, 14, 30}:
            await call.answer("Noto‘g‘ri kun.", show_alert=True)
            return
        await state.update_data(duration_days=days)
        await state.set_state(AdminContest.waiting_prize)
        await call.message.answer(
            f"Contest {days} kun davom etadi.\n"
            "Sovrin summasini dollar bilan yuboring (masalan: 200):"
        )
    await call.answer()

@router.message(AdminContest.waiting_start)
async def contest_start_time(message: Message, state: FSMContext):
    try:
        starts_at = parse_admin_datetime(message.text)
    except (TypeError, ValueError):
        await message.answer("Noto‘g‘ri sana. Format: YYYY-MM-DD HH:MM")
        return
    now = datetime.now(timezone.utc)
    if starts_at < now:
        await message.answer("Boshlanish vaqti hozirgi vaqtdan oldin bo‘la olmaydi.")
        return
    await state.update_data(starts_at=starts_at.isoformat())
    await state.set_state(AdminContest.waiting_end)
    await message.answer("Contest tugash sanasini yuboring:\nFormat: YYYY-MM-DD HH:MM")

@router.message(AdminContest.waiting_end)
async def contest_end_time(message: Message, state: FSMContext):
    try:
        ends_at = parse_admin_datetime(message.text)
    except (TypeError, ValueError):
        await message.answer("Noto‘g‘ri sana. Format: YYYY-MM-DD HH:MM")
        return
    data = await state.get_data()
    starts_at = datetime.fromisoformat(data["starts_at"])
    if ends_at <= starts_at:
        await message.answer("Tugash vaqti boshlanish vaqtidan keyin bo‘lishi kerak.")
        return
    await state.update_data(ends_at=ends_at.isoformat())
    await state.set_state(AdminContest.waiting_prize)
    await message.answer("Sovrin summasini dollar bilan yuboring (masalan: 200):")

@router.message(AdminContest.waiting_prize)
async def contest_prize(message: Message, state: FSMContext, db):
    try:
        prize_pool = int(message.text)
    except (TypeError, ValueError):
        await message.answer("Sovrin summasi raqam bo‘lishi kerak.")
        return
    if prize_pool < 0:
        await message.answer("Sovrin summasi manfiy bo‘la olmaydi.")
        return
    data = await state.get_data()
    if "duration_days" in data:
        starts_at = datetime.now(timezone.utc)
        ends_at = starts_at + timedelta(days=data["duration_days"])
    else:
        starts_at = datetime.fromisoformat(data["starts_at"])
        ends_at = datetime.fromisoformat(data["ends_at"])
    contest = await db.schedule_contest(
        db.settings.contest_title,
        message.from_user.id,
        starts_at,
        ends_at,
        prize_pool,
    )
    await state.clear()
    if not contest:
        await message.answer("Faol yoki rejalashtirilgan contest mavjud.")
        return
    await message.answer(
        "Contest rejalashtirildi:\n"
        f"Boshlanish: {starts_at.strftime('%Y-%m-%d %H:%M')} UTC\n"
        f"Tugash: {ends_at.strftime('%Y-%m-%d %H:%M')} UTC\n"
        f"Sovrin: ${prize_pool}"
    )

@router.message(AdminAction.waiting_block_id)
async def block_user_from_panel(message: Message, state: FSMContext, db):
    if message.from_user.id not in db.settings.admin_ids:
        await state.clear()
        await message.answer("Adminlar uchun.")
        return
    try:
        user_id = int(message.text)
    except (TypeError, ValueError):
        await message.answer("Telegram ID raqam bo‘lishi kerak.")
        return
    await db.set_user_blocked(user_id, True)
    await state.clear()
    await message.answer(f"Foydalanuvchi {user_id} bloklandi.")

@router.message(AdminAction.waiting_unblock_id)
async def unblock_user_from_panel(message: Message, state: FSMContext, db):
    if message.from_user.id not in db.settings.admin_ids:
        await state.clear()
        await message.answer("Adminlar uchun.")
        return
    try:
        user_id = int(message.text)
    except (TypeError, ValueError):
        await message.answer("Telegram ID raqam bo‘lishi kerak.")
        return
    await db.set_user_blocked(user_id, False)
    await state.clear()
    await message.answer(f"Foydalanuvchi {user_id} blokdan chiqarildi.")

@router.message(AdminAction.waiting_reject)
async def reject_story_from_panel(message: Message, state: FSMContext, db, bot):
    if message.from_user.id not in db.settings.admin_ids:
        await state.clear()
        await message.answer("Adminlar uchun.")
        return
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) != 2:
        await message.answer("Format: <story_id> <sabab>")
        return
    try:
        story_id = int(parts[0])
    except ValueError:
        await message.answer("Story ID raqam bo‘lishi kerak.")
        return
    reason = parts[1].strip()
    if not await db.claim_story(story_id):
        await state.clear()
        await message.answer("Bu hikoya allaqachon ko‘rib chiqilgan.")
        return
    story = await db.get_story(story_id)
    if not story:
        await state.clear()
        await message.answer("Hikoya topilmadi.")
        return
    await db.set_story_status(story_id, "rejected", reason=reason)
    await db.record_moderation(story_id, message.from_user.id, "reject", reason)
    await state.clear()
    await queue_notification(
        db,
        story.telegram_id,
        "story_rejected",
        f"❌ Hikoyangiz #{story_id} rad etildi.\nSabab: {reason}",
    )
    await message.answer(f"❌ #{story_id} rad etildi.")

@router.callback_query(F.data.startswith("cat:"))
async def choose_category(call: CallbackQuery, state: FSMContext, db):
    category = call.data.split(":")[1]
    if category not in VALID_CATEGORIES:
        await call.answer("Noto‘g‘ri kategoriya.", show_alert=True)
        return
    await state.update_data(category=category)
    await state.set_state(SubmitStory.waiting_content)
    lang = await db.get_language(call.from_user.id)
    await call.message.answer(tr(lang, "rules_text"))
    await call.message.answer(tr(lang, "send_content"))
    await call.answer()

@router.message(SubmitStory.waiting_content)
async def receive_story(message: Message, state: FSMContext, db, bot):
    kind, text, file_id, caption = get_content(message)
    if kind is None:
        lang = await db.get_language(message.from_user.id)
        await message.answer(tr(lang, "send_content"))
        return
    if await db.is_user_blocked(message.from_user.id):
        await message.answer("Hisobingiz bloklangan.")
        return
    if is_moderation_blocked(text or caption, db.settings.blocked_words):
        await state.clear()
        await message.answer(tr(await db.get_language(message.from_user.id), "moderation_blocked"))
        return
    if await db.count_recent_stories(message.from_user.id, db.settings.spam_cooldown_seconds) >= 1:
        await message.answer(tr(await db.get_language(message.from_user.id), "spam_cooldown"))
        return
    if await db.count_today_stories(message.from_user.id) >= db.settings.daily_story_limit:
        await message.answer(tr(await db.get_language(message.from_user.id), "daily_limit"))
        return
    content_source = text or caption or file_id or ""
    content_hash = hashlib.sha256(content_source.encode("utf-8")).hexdigest()
    if await db.has_duplicate_story(content_hash):
        await message.answer("Bu hikoya avval yuborilgan.")
        return
    data = await state.get_data()
    contest = await db.get_active_contest()
    story_id = await db.add_story(
        message.from_user.id,
        data["category"],
        kind,
        text,
        file_id,
        caption,
        contest.id if contest else None,
        content_hash,
    )
    await _qualify_referral_after_action(db, bot, message.from_user.id)
    await state.clear()
    lang = await db.get_language(message.from_user.id)
    await message.answer(
        tr(lang, "received").format(id=story_id),
        reply_markup=main_menu(lang, db.settings.telegram_webhook_url),
    )
    await queue_notification(
        db,
        message.from_user.id,
        "story_received",
        f"📥 Hikoyangiz #{story_id} qabul qilindi. Admin tekshiruvidan so‘ng xabar beramiz.",
    )

    # Send submission to every configured admin as a review card.
    user_tag = f"@{message.from_user.username}" if message.from_user.username else str(message.from_user.id)
    author_profile = await db.get_user_profile(message.from_user.id)
    header = (
        f"🆕 VOQEA | Ariza #{story_id}\n"
        f"👤 {user_tag}\n"
        f"🆔 Telegram ID: {message.from_user.id}\n"
        f"⭐ Jami ball: {author_profile['total_points']}\n"
        f"🤝 Referral ballari: {author_profile['referral_points']}\n"
        f"🏆 Contest ballari: {author_profile['contest_points']}\n"
        f"📈 Daraja: {referral_level(author_profile['referrals'])}\n"
        f"🔥 Streak: {author_profile['streak']}\n"
        f"📂 {data['category']}\n"
        f"🌐 {lang}"
    )
    for admin_id in db.settings.admin_ids:
        try:
            await bot.send_message(admin_id, header)
            await bot.copy_message(
                admin_id,
                message.chat.id,
                message.message_id,
                reply_markup=moderation_keyboard(story_id),
            )
        except Exception:
            # Admin must start the bot first; failed delivery does not lose the submission.
            logger.exception("Could not deliver story #%s to admin %s", story_id, admin_id)

@router.callback_query(F.data.startswith("mod:"))
async def moderate(call: CallbackQuery, db):
    if call.from_user.id not in db.settings.admin_ids:
        await call.answer("Adminlar uchun.", show_alert=True)
        return
    parts = call.data.split(":")
    if len(parts) != 3 or parts[1] not in {"mini", "channel", "both", "reject"}:
        await call.answer("Noto‘g‘ri amal.", show_alert=True)
        return
    _, action, raw_id = parts
    try:
        story_id = int(raw_id)
    except ValueError:
        await call.answer("Noto‘g‘ri ariza.", show_alert=True)
        return
    if action in {"mini", "channel", "both"}:
        if action == "mini":
            claimed = await db.claim_story(story_id)
        else:
            claimed = await db.queue_story_publication(
                story_id,
                call.from_user.id,
                destination=action,
            )
    else:
        claimed = await db.claim_story(story_id)
    if not claimed:
        await call.answer("Bu ariza allaqachon ko‘rib chiqilgan.", show_alert=True)
        return
    story = await db.get_story(story_id)
    if not story:
        await db.set_story_status(story_id, "pending")
        await call.answer("Bu ariza allaqachon ko‘rib chiqilgan.", show_alert=True)
        return
    if action == "mini":
        await db.set_story_status(story_id, "approved")
        await db.record_moderation(story_id, call.from_user.id, "approve_mini")
        await call.message.edit_reply_markup(reply_markup=None)
        await call.message.answer(f"📱 #{story_id} faqat Mini Appga joylandi.")
        await call.answer("Mini Appga joylandi")
    elif action in {"channel", "both"}:
        try:
            await call.message.edit_reply_markup(reply_markup=None)
            await call.message.answer(
                f"⏳ #{story_id} "
                + ("kanalga" if action == "channel" else "kanal va Mini Appga")
                + " nashr navbatiga qo‘shildi."
            )
        except Exception:
            logger.exception("Could not update moderation UI for story #%s", story_id)
        await call.answer("Nashr navbatiga qo‘shildi")
    elif action == "reject":
        await db.set_story_status(story_id, "rejected", reason="Admin tomonidan rad etildi")
        await db.record_moderation(story_id, call.from_user.id, "reject", "Admin tomonidan rad etildi")
        await call.message.edit_reply_markup(reply_markup=None)
        await call.message.answer(f"❌ #{story_id} rad etildi.")
        try:
            await queue_notification(
                db,
                story.telegram_id,
                "story_rejected",
                f"❌ Hikoyangiz #{story_id} rad etildi.",
            )
        except Exception:
            logger.exception("Could not notify user about rejected story #%s", story_id)
        await call.answer("Rad etildi")

@router.callback_query(F.data.startswith("vote:"))
async def vote(call: CallbackQuery, db, bot):
    parts = call.data.split(":")
    if len(parts) != 3:
        await call.answer("Noto‘g‘ri ovoz.", show_alert=True)
        return
    try:
        story_id = int(parts[1])
        value = int(parts[2])
    except ValueError:
        await call.answer("Noto‘g‘ri ovoz.", show_alert=True)
        return
    if value not in {-1, 1}:
        await call.answer("Noto‘g‘ri ovoz.", show_alert=True)
        return
    story = await db.get_story(story_id)
    if not story or story.status != "approved":
        await call.answer("Bu hikoya ovoz berish uchun mavjud emas.", show_alert=True)
        return
    if story.telegram_id == call.from_user.id:
        await call.answer("O‘z hikoyangizga ovoz bera olmaysiz.", show_alert=True)
        return
    settings = db.settings
    if settings is None:
        raise RuntimeError("Database settings must be initialized before voting")
    try:
        member = await bot.get_chat_member(settings.channel_id, call.from_user.id)
    except TelegramAPIError:
        logger.exception(
            "Could not verify channel membership for Telegram user %s",
            call.from_user.id,
        )
        await call.answer("Ovoz berish vaqtincha ishlamayapti.", show_alert=True)
        return
    is_member = member.status in {
        ChatMemberStatus.CREATOR,
        ChatMemberStatus.ADMINISTRATOR,
        ChatMemberStatus.MEMBER,
    } or (member.status == ChatMemberStatus.RESTRICTED and member.is_member)
    if not is_member:
        await call.answer("Ovoz berish uchun kanalga a’zo bo‘ling.", show_alert=True)
        return
    score, _, created, _ = await db.set_vote(story_id, call.from_user.id, value)
    if not created:
        await call.answer("Bu hikoya uchun allaqachon ovoz bergansiz.", show_alert=True)
        return
    try:
        await db.qualify_referral_for_action(call.from_user.id)
    except SQLAlchemyError:
        logger.exception(
            "Could not qualify referral for Telegram user %s",
            call.from_user.id,
        )
    await queue_notification(
        db,
        story.telegram_id,
        "story_vote",
        f"⭐ Hikoyangiz #{story_id} uchun yangi ovoz. Joriy ball: {score}",
    )
    await call.message.edit_reply_markup(reply_markup=vote_keyboard(story_id, score))
    await call.answer("Ovozingiz qabul qilindi.")
