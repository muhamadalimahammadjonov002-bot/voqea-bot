from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
    WebAppInfo,
)
from app.i18n import tr

def language_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="🇺🇿 O‘zbek", callback_data="lang:uz"),
        InlineKeyboardButton(text="🇷🇺 Русский", callback_data="lang:ru"),
        InlineKeyboardButton(text="🇬🇧 English", callback_data="lang:en"),
    ]])

def main_menu(lang: str, web_app_url: str | None = None):
    mini_app_row = []
    if web_app_url:
        mini_app_row = [
            KeyboardButton(
                text="VOQEA",
                web_app=WebAppInfo(url=web_app_url.rstrip("/")),
            )
        ]
    return ReplyKeyboardMarkup(
        keyboard=[
            *([mini_app_row] if mini_app_row else []),
            [KeyboardButton(text=tr(lang, "send_story")), KeyboardButton(text=tr(lang, "contest"))],
            [KeyboardButton(text=tr(lang, "rating")), KeyboardButton(text=tr(lang, "my_stories"))],
            [KeyboardButton(text=tr(lang, "rules")), KeyboardButton(text=tr(lang, "profile"))],
            [KeyboardButton(text=tr(lang, "invite")), KeyboardButton(text=tr(lang, "notifications"))],
        ],
        resize_keyboard=True,
        input_field_placeholder="VOQEA",
    )

def category_keyboard(lang: str):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=tr(lang, "category_real"), callback_data="cat:real")],
        [InlineKeyboardButton(text=tr(lang, "category_history"), callback_data="cat:history")],
        [InlineKeyboardButton(text=tr(lang, "category_funny"), callback_data="cat:funny")],
        [InlineKeyboardButton(text=tr(lang, "category_fiction"), callback_data="cat:fiction")],
    ])

def moderation_keyboard(story_id: int):
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="📱 Mini App",
                    callback_data=f"mod:mini:{story_id}",
                ),
                InlineKeyboardButton(
                    text="📢 Kanal",
                    callback_data=f"mod:channel:{story_id}",
                ),
            ],
            [
                InlineKeyboardButton(
                    text="📱+📢 Ikkalasi",
                    callback_data=f"mod:both:{story_id}",
                ),
            ],
            [
                InlineKeyboardButton(
                    text="❌ Rad etish",
                    callback_data=f"mod:reject:{story_id}",
                )
            ],
        ]
    )

def vote_keyboard(story_id: int, score: int = 0, share_url: str | None = None):
    buttons = [
        InlineKeyboardButton(text=f"👍 {score}", callback_data=f"vote:{story_id}:1"),
        InlineKeyboardButton(text="👎", callback_data=f"vote:{story_id}:-1"),
    ]
    rows = [buttons]
    if share_url:
        rows.append([InlineKeyboardButton(text="📤 Do‘stlarga yuborish", url=share_url)])
    return InlineKeyboardMarkup(inline_keyboard=rows)

def admin_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📥 Pending", callback_data="admin:pending")],
        [InlineKeyboardButton(text="📊 Statistika", callback_data="admin:stats")],
        [InlineKeyboardButton(text="📝 Moderatsiya tarixi", callback_data="admin:history")],
        [InlineKeyboardButton(text="🏆 Tanlovni boshlash", callback_data="admin:start_contest")],
        [InlineKeyboardButton(text="📅 Contest rejalashtirish", callback_data="admin:setup_contest")],
        [InlineKeyboardButton(text="🏁 Tanlovni yakunlash", callback_data="admin:end_contest")],
        [InlineKeyboardButton(text="🚫 Foydalanuvchini bloklash", callback_data="admin:block")],
        [InlineKeyboardButton(text="✅ Blokdan chiqarish", callback_data="admin:unblock")],
        [InlineKeyboardButton(text="❌ Hikoyani rad etish", callback_data="admin:reject")],
    ])

def contest_duration_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="1 kun", callback_data="contest:days:1"),
            InlineKeyboardButton(text="3 kun", callback_data="contest:days:3"),
            InlineKeyboardButton(text="7 kun", callback_data="contest:days:7"),
        ],
        [
            InlineKeyboardButton(text="14 kun", callback_data="contest:days:14"),
            InlineKeyboardButton(text="30 kun", callback_data="contest:days:30"),
        ],
        [InlineKeyboardButton(text="🗓 Maxsus sana", callback_data="contest:custom")],
    ])

def invite_keyboard(share_url: str, lang: str):
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text=tr(lang, "share_invite"), url=share_url),
    ]])

def notification_keyboard(lang: str):
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text=tr(lang, "notifications_enable"), callback_data="notify:on"),
        InlineKeyboardButton(text=tr(lang, "notifications_disable"), callback_data="notify:off"),
    ]])
