from pyrogram import Client, filters
from pyrogram.types import Message, InlineKeyboardMarkup, InlineKeyboardButton
from database import add_user, get_session
import logging

logger = logging.getLogger(__name__)

START_TEXT = """
👋 **Welcome to Auto Forward Bot!**

I can forward messages from any Telegram chat/channel to another — automatically, silently, and with filters.

**What you can do:**
• Login with your Telegram account
• Set source and destination chats
• Add keyword/media filters
• Forward without the "Forwarded from" tag
• Run multiple forwarding tasks at once

**Getting Started:**
1. Use /login to connect your Telegram account
2. Use /addtask to set up a forwarding rule
3. Use /tasks to manage your tasks

Need help? Use /help
"""

HELP_TEXT = """
📖 **Auto Forward Bot — Commands**

**Account:**
• /login — Connect your Telegram account (required to forward)
• /logout — Disconnect your account

**Forwarding Tasks:**
• /addtask — Create a new forwarding task (step-by-step)
• /tasks — List all your forwarding tasks
• /deltask `<task_id>` — Delete a forwarding task
• /pause `<task_id>` — Pause a task
• /resume `<task_id>` — Resume a paused task

**Settings & Filters:**
• /settings — Toggle filters (texts, docs, videos, photos, audios, voices,
  animations, stickers, polls, skip duplicate, forward tag)

**Bulk Forwarding (copy existing history):**
• /bulkforward — Copy all files from a source channel
• /bulkstatus — Check running/saved bulk jobs
• /stopbulk — Pause a running bulk job (saves position)
• /resumebulk — Resume from where you stopped

**Tips:**
• Source/destination can be username, invite link, or numeric ID
• You must be a member of source and destination chats
• Bot must be admin in destination channel (if posting there)
• Skip duplicate (in /settings) prevents re-copying files already forwarded
"""


def setup_start_handlers(app: Client):
    @app.on_message(filters.command("start") & filters.private)
    async def start_handler(client: Client, message: Message):
        await add_user(
            message.from_user.id,
            message.from_user.username,
            message.from_user.first_name,
        )
        session = await get_session(message.from_user.id)
        status = "✅ You are logged in." if session else "❌ Not logged in. Use /login to connect."

        keyboard = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("➕ Add Task", callback_data="addtask"),
                InlineKeyboardButton("📋 My Tasks", callback_data="listtasks"),
            ],
            [
                InlineKeyboardButton("🔑 Login", callback_data="login"),
                InlineKeyboardButton("❓ Help", callback_data="help"),
            ],
        ])
        await message.reply(
            START_TEXT + f"\n**Account status:** {status}",
            reply_markup=keyboard,
        )

    @app.on_message(filters.command("help") & filters.private)
    async def help_handler(client: Client, message: Message):
        await message.reply(HELP_TEXT)

    @app.on_callback_query(filters.regex("^help$"))
    async def help_cb(client: Client, cb):
        await cb.message.edit(HELP_TEXT)

    @app.on_callback_query(filters.regex("^login$"))
    async def login_cb(client: Client, cb):
        await cb.answer()
        await cb.message.reply("Use /login to connect your Telegram account.")
