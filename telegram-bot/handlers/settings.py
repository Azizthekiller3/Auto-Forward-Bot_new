"""
/settings — interactive filter settings panel.

Page 1: Forward tag · Texts · Documents · Videos · Photos · Audios
Page 2: Voices · Animations · Stickers · Skip duplicate · Polls
"""

from pyrogram import Client, filters
from pyrogram.types import InlineKeyboardMarkup, InlineKeyboardButton, Message, CallbackQuery
from database import get_user_settings, toggle_user_setting, DEFAULT_SETTINGS
import logging

logger = logging.getLogger(__name__)

# Ordered list of (setting_key, display_label)
FILTER_SETTINGS_PAGE1 = [
    ("forward_tag",    "🏷 Forward tag"),
    ("texts",          "✏️ Texts"),
    ("documents",      "🗂 Documents"),
    ("videos",         "🎬 Videos"),
    ("photos",         "📷 Photos"),
    ("audios",         "🎧 Audios"),
]

FILTER_SETTINGS_PAGE2 = [
    ("voices",         "🎤 Voices"),
    ("animations",     "🎭 Animations"),
    ("stickers",       "🎨 Stickers"),
    ("skip_duplicate", "🔁 Skip duplicate"),
    ("polls",          "📊 Polls"),
]


def _tick(val: bool) -> str:
    return "✅" if val else "❌"


def _build_filter_keyboard(settings: dict, page: int, user_id: int) -> InlineKeyboardMarkup:
    """Build the inline keyboard for a filter page."""
    page_items = FILTER_SETTINGS_PAGE1 if page == 1 else FILTER_SETTINGS_PAGE2
    rows = []
    for key, label in page_items:
        val = settings.get(key, DEFAULT_SETTINGS.get(key, True))
        rows.append([
            InlineKeyboardButton(label, callback_data=f"stg_lbl_{key}_{user_id}"),
            InlineKeyboardButton(_tick(val), callback_data=f"stg_tog_{key}_{page}_{user_id}"),
        ])

    # Navigation row
    if page == 1:
        nav = [
            InlineKeyboardButton("◀️ Back", callback_data=f"stg_main_{user_id}"),
            InlineKeyboardButton("Next ▶️", callback_data=f"stg_pg_2_{user_id}"),
        ]
    else:
        nav = [
            InlineKeyboardButton("◀️ Back", callback_data=f"stg_pg_1_{user_id}"),
            InlineKeyboardButton("End ✅", callback_data=f"stg_main_{user_id}"),
        ]
    rows.append(nav)
    return InlineKeyboardMarkup(rows)


def _build_main_keyboard(user_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🎛 Filters", callback_data=f"stg_pg_1_{user_id}"),
            InlineKeyboardButton("ℹ️ About", callback_data=f"stg_about_{user_id}"),
        ],
        [
            InlineKeyboardButton("◀️ Close", callback_data=f"stg_close_{user_id}"),
        ],
    ])


SETTINGS_HEADER = "⚙️ **Settings Panel**\n\nManage how messages are forwarded."

FILTERS_HEADER = (
    "🎛 **Custom Filters**\n\n"
    "Configure which types of messages to forward.\n"
    "Tap the ✅/❌ to toggle each type."
)


def setup_settings_handlers(app: Client):

    @app.on_message(filters.command("settings") & filters.private)
    async def settings_cmd(client: Client, message: Message):
        user_id = message.from_user.id
        await message.reply(
            SETTINGS_HEADER,
            reply_markup=_build_main_keyboard(user_id),
        )

    # ── Main panel ──────────────────────────────────────────────────────────

    @app.on_callback_query(filters.regex(r"^stg_main_(\d+)$"))
    async def stg_main_cb(client: Client, cb: CallbackQuery):
        if not _owner_check(cb):
            return
        user_id = cb.from_user.id
        await cb.answer()
        await cb.message.edit_text(
            SETTINGS_HEADER,
            reply_markup=_build_main_keyboard(user_id),
        )

    # ── Filter pages ────────────────────────────────────────────────────────

    @app.on_callback_query(filters.regex(r"^stg_pg_(\d+)_(\d+)$"))
    async def stg_page_cb(client: Client, cb: CallbackQuery):
        if not _owner_check(cb):
            return
        page = int(cb.matches[0].group(1))
        user_id = int(cb.matches[0].group(2))
        await cb.answer()
        settings = await get_user_settings(user_id)
        await cb.message.edit_text(
            FILTERS_HEADER,
            reply_markup=_build_filter_keyboard(settings, page, user_id),
        )

    # ── Toggle a setting ─────────────────────────────────────────────────────

    @app.on_callback_query(filters.regex(r"^stg_tog_(\w+)_(\d+)_(\d+)$"))
    async def stg_toggle_cb(client: Client, cb: CallbackQuery):
        if not _owner_check(cb):
            return
        key = cb.matches[0].group(1)
        page = int(cb.matches[0].group(2))
        user_id = int(cb.matches[0].group(3))
        await cb.answer()

        new_val = await toggle_user_setting(user_id, key)
        logger.info(f"User {user_id} toggled '{key}' -> {new_val}")

        # Re-render the same page with updated values
        settings = await get_user_settings(user_id)
        await cb.message.edit_reply_markup(
            reply_markup=_build_filter_keyboard(settings, page, user_id)
        )

    # ── Label buttons (cosmetic — just show a tooltip) ─────────────────────

    @app.on_callback_query(filters.regex(r"^stg_lbl_(\w+)_(\d+)$"))
    async def stg_label_cb(client: Client, cb: CallbackQuery):
        key = cb.matches[0].group(1)
        tips = {
            "forward_tag":    "When ON, messages show 'Forwarded from …'. When OFF, sent as a copy.",
            "texts":          "Forward plain text messages.",
            "documents":      "Forward files/documents.",
            "videos":         "Forward video files.",
            "photos":         "Forward photos.",
            "audios":         "Forward audio/music files.",
            "voices":         "Forward voice messages.",
            "animations":     "Forward GIF/animations.",
            "stickers":       "Forward stickers.",
            "skip_duplicate": "Skip files already copied in previous runs (uses file_unique_id).",
            "polls":          "Forward polls.",
        }
        await cb.answer(tips.get(key, "Tap the ✅/❌ button to toggle."), show_alert=True)

    # ── About ────────────────────────────────────────────────────────────────

    @app.on_callback_query(filters.regex(r"^stg_about_(\d+)$"))
    async def stg_about_cb(client: Client, cb: CallbackQuery):
        if not _owner_check(cb):
            return
        user_id = int(cb.matches[0].group(1))
        await cb.answer()
        await cb.message.edit_text(
            "ℹ️ **About Settings**\n\n"
            "These filters apply to **all** your forwarding tasks.\n\n"
            "• **Filter toggles** — control which message types get forwarded\n"
            "• **Skip duplicate** — avoids re-sending files already copied in a previous bulk run\n"
            "• **Forward tag** — when OFF, messages appear as if sent by you (no 'Forwarded from' label)\n\n"
            "Use /settings anytime to change these.",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("◀️ Back", callback_data=f"stg_main_{user_id}")]
            ]),
        )

    # ── Close ────────────────────────────────────────────────────────────────

    @app.on_callback_query(filters.regex(r"^stg_close_(\d+)$"))
    async def stg_close_cb(client: Client, cb: CallbackQuery):
        if not _owner_check(cb):
            return
        await cb.answer("Settings closed.")
        await cb.message.delete()


def _owner_check(cb: CallbackQuery) -> bool:
    """Ensure only the user who opened the panel can interact with it."""
    m = cb.matches[0] if cb.matches else None
    if m is None:
        return True  # no user_id in pattern — allow
    # Last group is always user_id for our patterns that have it
    groups = m.groups()
    if not groups:
        return True
    try:
        owner_id = int(groups[-1])
        if cb.from_user.id != owner_id:
            import asyncio
            asyncio.create_task(cb.answer("This panel belongs to another user.", show_alert=True))
            return False
    except (ValueError, IndexError):
        pass
    return True
