"""
/settings — filter toggles · caption editor · MongoDB URL setup

Filters page 1 : Forward tag · Texts · Documents · Videos · Photos · Audios
Filters page 2 : Voices · Animations · Stickers · Skip duplicate · Polls
Caption panel  : mode selector (keep / strip / prefix / suffix / replace) + text input
MongoDB panel  : show status · "+ Add Mongo URL" conversation
"""

from pyrogram import Client, filters
from pyrogram.types import (
    InlineKeyboardMarkup, InlineKeyboardButton,
    Message, CallbackQuery,
)
from database import (
    get_user_settings, toggle_user_setting, set_user_setting,
    DEFAULT_SETTINGS,
)
import logging

logger = logging.getLogger(__name__)

# ── Conversation state dicts ──────────────────────────────────────────────────
# caption_states : user_id -> {"mode": str}
# mongo_states   : user_id -> True  (waiting for URI)
caption_states: dict[int, dict] = {}
mongo_states:   dict[int, bool] = {}

# ── Filter pages ───────────────────────────────────────────────────────────────

FILTER_PAGE1 = [
    ("forward_tag",    "🏷 Forward tag"),
    ("texts",          "✏️ Texts"),
    ("documents",      "🗂 Documents"),
    ("videos",         "🎬 Videos"),
    ("photos",         "📷 Photos"),
    ("audios",         "🎧 Audios"),
]
FILTER_PAGE2 = [
    ("voices",         "🎤 Voices"),
    ("animations",     "🎭 Animations"),
    ("stickers",       "🎨 Stickers"),
    ("skip_duplicate", "🔁 Skip duplicate"),
    ("polls",          "📊 Polls"),
]
LABEL_TIPS = {
    "forward_tag":    "ON = keep 'Forwarded from' label. OFF = copy silently.",
    "texts":          "Forward plain text messages.",
    "documents":      "Forward files / documents.",
    "videos":         "Forward video files.",
    "photos":         "Forward photos.",
    "audios":         "Forward audio / music.",
    "voices":         "Forward voice messages.",
    "animations":     "Forward GIFs / animations.",
    "stickers":       "Forward stickers.",
    "skip_duplicate": "Skip files already copied in a previous bulk run.",
    "polls":          "Forward polls.",
}

ALL_COMMANDS = [
    "start", "help", "login", "logout", "cancel",
    "addtask", "tasks", "deltask", "pause", "resume",
    "broadcast", "stats", "settings",
    "bulkforward", "bulkstatus", "stopbulk", "resumebulk",
]

# ── UI helpers ─────────────────────────────────────────────────────────────────

def _tick(val: bool) -> str:
    return "✅" if val else "❌"

def _short(s: str, n: int = 28) -> str:
    return (s[:n] + "…") if len(s) > n else s

def _cap_mode_label(mode: str) -> str:
    return {
        "keep":    "🔄 Keep original",
        "strip":   "✂️ Strip captions",
        "prefix":  "⬆️ Add prefix",
        "suffix":  "⬇️ Add suffix",
        "replace": "🔀 Replace all",
    }.get(mode, mode)

# ── Keyboard builders ──────────────────────────────────────────────────────────

def _main_kb(user_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🎛 Filters",  callback_data=f"stg_pg_1_{user_id}"),
            InlineKeyboardButton("✏️ Caption",  callback_data=f"stg_cap_{user_id}"),
        ],
        [
            InlineKeyboardButton("📦 MongoDB",  callback_data=f"stg_mongo_{user_id}"),
            InlineKeyboardButton("ℹ️ About",    callback_data=f"stg_about_{user_id}"),
        ],
        [
            InlineKeyboardButton("✖️ Close",    callback_data=f"stg_close_{user_id}"),
        ],
    ])

def _filter_kb(settings: dict, page: int, user_id: int) -> InlineKeyboardMarkup:
    items = FILTER_PAGE1 if page == 1 else FILTER_PAGE2
    rows = []
    for key, label in items:
        val = settings.get(key, DEFAULT_SETTINGS.get(key, True))
        rows.append([
            InlineKeyboardButton(label,      callback_data=f"stg_lbl_{key}_{user_id}"),
            InlineKeyboardButton(_tick(val), callback_data=f"stg_tog_{key}_{page}_{user_id}"),
        ])
    if page == 1:
        rows.append([
            InlineKeyboardButton("◀️ Back",  callback_data=f"stg_main_{user_id}"),
            InlineKeyboardButton("Next ▶️",  callback_data=f"stg_pg_2_{user_id}"),
        ])
    else:
        rows.append([
            InlineKeyboardButton("◀️ Back",  callback_data=f"stg_pg_1_{user_id}"),
            InlineKeyboardButton("Done ✅",  callback_data=f"stg_main_{user_id}"),
        ])
    return InlineKeyboardMarkup(rows)

def _caption_kb(settings: dict, user_id: int) -> InlineKeyboardMarkup:
    mode = settings.get("caption_mode", "keep")

    def mb(m: str) -> InlineKeyboardButton:
        label = _cap_mode_label(m) + (" ◉" if mode == m else "")
        return InlineKeyboardButton(label, callback_data=f"stg_cap_mode_{m}_{user_id}")

    prefix  = settings.get("caption_prefix",  "") or "—"
    suffix  = settings.get("caption_suffix",  "") or "—"
    replace = settings.get("caption_replace", "") or "—"
    cur_text = prefix if mode == "prefix" else suffix if mode == "suffix" else replace

    return InlineKeyboardMarkup([
        [mb("keep"),    mb("strip")],
        [mb("prefix"),  mb("suffix")],
        [mb("replace")],
        [InlineKeyboardButton(
            f"📝 Set text  ›  {_short(cur_text)}",
            callback_data=f"stg_cap_settext_{user_id}",
        )],
        [InlineKeyboardButton("◀️ Back", callback_data=f"stg_main_{user_id}")],
    ])

def _caption_text_body(settings: dict) -> str:
    mode    = settings.get("caption_mode",    "keep")
    prefix  = settings.get("caption_prefix",  "")
    suffix  = settings.get("caption_suffix",  "")
    replace = settings.get("caption_replace", "")
    extra = ""
    if mode == "prefix"  and prefix:  extra = f"\nPrefix text: `{prefix}`"
    if mode == "suffix"  and suffix:  extra = f"\nSuffix text: `{suffix}`"
    if mode == "replace" and replace: extra = f"\nReplacement: `{replace}`"
    return (
        f"✏️ **Caption Settings**\n\n"
        f"Current mode: **{_cap_mode_label(mode)}**{extra}\n\n"
        f"• **Keep original** — don't touch captions\n"
        f"• **Strip** — remove all captions\n"
        f"• **Add prefix** — prepend text before caption\n"
        f"• **Add suffix** — append text after caption\n"
        f"• **Replace all** — use your own text entirely\n\n"
        f"Pick a mode, then tap **Set text** to enter the custom text."
    )

def _mongo_kb(user_id: int, has_uri: bool) -> InlineKeyboardMarkup:
    rows = []
    if has_uri:
        rows.append([InlineKeyboardButton("🔄 Change URL", callback_data=f"stg_mongo_add_{user_id}")])
    else:
        rows.append([InlineKeyboardButton("➕ Add Mongo URL", callback_data=f"stg_mongo_add_{user_id}")])
    rows.append([InlineKeyboardButton("◀️ Back", callback_data=f"stg_main_{user_id}")])
    return InlineKeyboardMarkup(rows)

def _mongo_text(has_uri: bool, masked_uri: str = "") -> str:
    status = "✅ Connected" if has_uri else "❌ Not configured"
    uri_line = f"\nURI: `{masked_uri}`" if has_uri else ""
    return (
        f"📦 **Database (MongoDB)**\n\n"
        f"Status: {status}{uri_line}\n\n"
        f"Database is required to:\n"
        f"• Store your login session\n"
        f"• Track duplicate files (skip-duplicate feature)\n"
        f"• Save bulk forward progress across restarts\n\n"
        f"Without it, all data is lost when the bot restarts.\n\n"
        f"**Get a free MongoDB:**\n"
        f"1. Go to [mongodb.com/cloud/atlas](https://mongodb.com/cloud/atlas)\n"
        f"2. Create a FREE cluster\n"
        f"3. Database Access → add user with read/write\n"
        f"4. Network Access → allow `0.0.0.0/0`\n"
        f"5. Connect → Drivers → copy the URI\n"
        f"6. Paste it here using the button below"
    )

def _mask_uri(uri: str) -> str:
    """Hide password in mongodb+srv://user:pass@host/... → ***@host/..."""
    try:
        at = uri.rindex("@")
        scheme_end = uri.index("://") + 3
        return uri[:scheme_end] + "***@" + uri[at + 1:]
    except Exception:
        return uri[:20] + "***"

# ── Handler setup ──────────────────────────────────────────────────────────────

def setup_settings_handlers(app: Client):

    # /settings command ───────────────────────────────────────────────────────

    @app.on_message(filters.command("settings") & filters.private)
    async def settings_cmd(client: Client, message: Message):
        user_id = message.from_user.id
        await message.reply(
            "⚙️ **Settings Panel**\n\nManage how messages are forwarded.",
            reply_markup=_main_kb(user_id),
        )

    # Conversation catch-all (caption text input + mongo URL input) ───────────

    @app.on_message(filters.private & ~filters.command(ALL_COMMANDS))
    async def settings_input_handler(client: Client, message: Message):
        user_id = message.from_user.id
        text    = (message.text or "").strip()

        # ── MongoDB URL input ─────────────────────────────────────────────────
        if user_id in mongo_states:
            mongo_states.pop(user_id)
            uri = text

            if not (uri.startswith("mongodb://") or uri.startswith("mongodb+srv://")):
                await message.reply(
                    "❌ That doesn't look like a valid MongoDB URI.\n\n"
                    "It should start with `mongodb://` or `mongodb+srv://`\n\n"
                    "Try again with /settings → 📦 MongoDB."
                )
                return

            await message.reply("⏳ Validating connection…")
            try:
                import motor.motor_asyncio
                test_client = motor.motor_asyncio.AsyncIOMotorClient(
                    uri, serverSelectionTimeoutMS=5000
                )
                await test_client.admin.command("ping")
                test_client.close()
            except Exception as e:
                await message.reply(
                    f"❌ **Could not connect:** `{e}`\n\n"
                    "Please check your URI, username, password and network access settings."
                )
                return

            # Save it
            from config import update_mongodb_uri
            update_mongodb_uri(uri)

            from database import ensure_duplicate_index
            try:
                await ensure_duplicate_index()
            except Exception:
                pass

            await message.reply(
                f"✅ **MongoDB connected!**\n\n"
                f"URI: `{_mask_uri(uri)}`\n\n"
                f"Your sessions and duplicate tracking are now persistent.\n"
                f"You can now /login and use all features.",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("⚙️ Back to Settings",
                                         callback_data=f"stg_main_{user_id}")]
                ]),
            )
            return

        # ── Caption text input ────────────────────────────────────────────────
        if user_id not in caption_states:
            return

        state = caption_states.pop(user_id)
        mode  = state["mode"]

        if not text:
            await message.reply("❌ Empty text — caption not changed.")
            return

        key_map = {"prefix": "caption_prefix", "suffix": "caption_suffix", "replace": "caption_replace"}
        db_key  = key_map.get(mode)
        if db_key:
            await set_user_setting(user_id, db_key, text)

        settings = await get_user_settings(user_id)
        await message.reply(
            f"✅ Saved! Mode: **{_cap_mode_label(mode)}**\nText: `{_short(text)}`",
            reply_markup=_caption_kb(settings, user_id),
        )

    # Main panel ──────────────────────────────────────────────────────────────

    @app.on_callback_query(filters.regex(r"^stg_main_(\d+)$"))
    async def stg_main_cb(client: Client, cb: CallbackQuery):
        if not _owner_check(cb): return
        user_id = cb.from_user.id
        caption_states.pop(user_id, None)
        mongo_states.pop(user_id, None)
        await cb.answer()
        await cb.message.edit_text(
            "⚙️ **Settings Panel**\n\nManage how messages are forwarded.",
            reply_markup=_main_kb(user_id),
        )

    # Filter pages ────────────────────────────────────────────────────────────

    @app.on_callback_query(filters.regex(r"^stg_pg_(\d+)_(\d+)$"))
    async def stg_page_cb(client: Client, cb: CallbackQuery):
        if not _owner_check(cb): return
        page    = int(cb.matches[0].group(1))
        user_id = int(cb.matches[0].group(2))
        await cb.answer()
        settings = await get_user_settings(user_id)
        await cb.message.edit_text(
            "🎛 **Custom Filters**\n\nConfigure which message types to forward.\nTap ✅/❌ to toggle.",
            reply_markup=_filter_kb(settings, page, user_id),
        )

    @app.on_callback_query(filters.regex(r"^stg_tog_(\w+)_(\d+)_(\d+)$"))
    async def stg_toggle_cb(client: Client, cb: CallbackQuery):
        if not _owner_check(cb): return
        key     = cb.matches[0].group(1)
        page    = int(cb.matches[0].group(2))
        user_id = int(cb.matches[0].group(3))
        await cb.answer()
        new_val  = await toggle_user_setting(user_id, key)
        logger.info(f"User {user_id} toggled '{key}' → {new_val}")
        settings = await get_user_settings(user_id)
        await cb.message.edit_reply_markup(reply_markup=_filter_kb(settings, page, user_id))

    @app.on_callback_query(filters.regex(r"^stg_lbl_(\w+)_(\d+)$"))
    async def stg_label_cb(client: Client, cb: CallbackQuery):
        key = cb.matches[0].group(1)
        await cb.answer(LABEL_TIPS.get(key, "Tap ✅/❌ to toggle."), show_alert=True)

    # Caption panel ───────────────────────────────────────────────────────────

    @app.on_callback_query(filters.regex(r"^stg_cap_(\d+)$"))
    async def stg_caption_cb(client: Client, cb: CallbackQuery):
        if not _owner_check(cb): return
        user_id  = int(cb.matches[0].group(1))
        await cb.answer()
        settings = await get_user_settings(user_id)
        await cb.message.edit_text(
            _caption_text_body(settings),
            reply_markup=_caption_kb(settings, user_id),
        )

    @app.on_callback_query(filters.regex(r"^stg_cap_mode_(\w+)_(\d+)$"))
    async def stg_cap_mode_cb(client: Client, cb: CallbackQuery):
        if not _owner_check(cb): return
        mode    = cb.matches[0].group(1)
        user_id = int(cb.matches[0].group(2))
        await cb.answer()
        await set_user_setting(user_id, "caption_mode", mode)
        settings = await get_user_settings(user_id)
        await cb.message.edit_text(
            _caption_text_body(settings),
            reply_markup=_caption_kb(settings, user_id),
        )

    @app.on_callback_query(filters.regex(r"^stg_cap_settext_(\d+)$"))
    async def stg_cap_settext_cb(client: Client, cb: CallbackQuery):
        if not _owner_check(cb): return
        user_id  = int(cb.matches[0].group(1))
        settings = await get_user_settings(user_id)
        mode     = settings.get("caption_mode", "keep")

        if mode in ("keep", "strip"):
            await cb.answer(
                f"'{_cap_mode_label(mode)}' mode doesn't need custom text.\n"
                "Switch to prefix, suffix, or replace first.",
                show_alert=True,
            )
            return
        await cb.answer()
        caption_states[user_id] = {"mode": mode}
        await cb.message.reply(
            f"✏️ **Enter your caption text for '{_cap_mode_label(mode)}' mode:**\n\n"
            f"Send the text you want to use as the "
            f"{'prefix' if mode == 'prefix' else 'suffix' if mode == 'suffix' else 'replacement'}.\n\n"
            f"Telegram formatting (bold, italic, etc.) is supported.\n"
            f"Send /cancel to abort."
        )

    # MongoDB panel ───────────────────────────────────────────────────────────

    @app.on_callback_query(filters.regex(r"^stg_mongo_(\d+)$"))
    async def stg_mongo_cb(client: Client, cb: CallbackQuery):
        if not _owner_check(cb): return
        user_id = int(cb.matches[0].group(1))
        await cb.answer()
        from config import MONGODB_URI
        has_uri = bool(MONGODB_URI)
        masked  = _mask_uri(MONGODB_URI) if has_uri else ""
        await cb.message.edit_text(
            _mongo_text(has_uri, masked),
            reply_markup=_mongo_kb(user_id, has_uri),
            disable_web_page_preview=True,
        )

    @app.on_callback_query(filters.regex(r"^stg_mongo_add_(\d+)$"))
    async def stg_mongo_add_cb(client: Client, cb: CallbackQuery):
        if not _owner_check(cb): return
        user_id = int(cb.matches[0].group(1))
        await cb.answer()
        mongo_states[user_id] = True
        await cb.message.reply(
            "📦 **Send your MongoDB connection URI:**\n\n"
            "Format: `mongodb+srv://user:password@cluster.mongodb.net/`\n\n"
            "**How to get it:**\n"
            "1. mongodb.com/cloud/atlas → Create free cluster\n"
            "2. Database Access → Add user (read+write)\n"
            "3. Network Access → Add `0.0.0.0/0`\n"
            "4. Connect → Drivers → Copy URI → replace `<password>`\n\n"
            "Send /cancel to abort."
        )

    # About ───────────────────────────────────────────────────────────────────

    @app.on_callback_query(filters.regex(r"^stg_about_(\d+)$"))
    async def stg_about_cb(client: Client, cb: CallbackQuery):
        if not _owner_check(cb): return
        user_id = int(cb.matches[0].group(1))
        await cb.answer()
        await cb.message.edit_text(
            "ℹ️ **About Settings**\n\n"
            "All settings apply globally to **all** your forwarding tasks.\n\n"
            "**🎛 Filters** — control which message types get forwarded\n"
            "**✏️ Caption** — add prefix/suffix, strip, or replace captions\n"
            "**📦 MongoDB** — add/change your database URL in-chat\n"
            "**🔁 Skip duplicate** — tracks file IDs to prevent re-sending\n"
            "**🏷 Forward tag** — OFF = no 'Forwarded from' label\n\n"
            "Use /settings anytime to update these.",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("◀️ Back", callback_data=f"stg_main_{user_id}")]
            ]),
        )

    # Close ───────────────────────────────────────────────────────────────────

    @app.on_callback_query(filters.regex(r"^stg_close_(\d+)$"))
    async def stg_close_cb(client: Client, cb: CallbackQuery):
        if not _owner_check(cb): return
        user_id = int(cb.matches[0].group(1))
        caption_states.pop(user_id, None)
        mongo_states.pop(user_id, None)
        await cb.answer("Settings closed.")
        try:
            await cb.message.delete()
        except Exception:
            pass


# ── Ownership guard ────────────────────────────────────────────────────────────

def _owner_check(cb: CallbackQuery) -> bool:
    if not cb.matches:
        return True
    groups = cb.matches[0].groups()
    if not groups:
        return True
    try:
        owner_id = int(groups[-1])
        if cb.from_user.id != owner_id:
            import asyncio
            asyncio.create_task(
                cb.answer("This panel belongs to another user.", show_alert=True)
            )
            return False
    except (ValueError, IndexError):
        pass
    return True
