from pyrogram import Client, filters
from pyrogram.types import Message, InlineKeyboardMarkup, InlineKeyboardButton
from database import get_session
from handlers.auth import login_states
from config import API_ID, API_HASH
import asyncio
import logging

logger = logging.getLogger(__name__)

# Tracks per-user bulk setup state
bulk_states: dict[int, dict] = {}


def setup_bulk_handlers(app: Client):

    @app.on_message(filters.command("bulkforward") & filters.private)
    async def bulkforward_handler(client: Client, message: Message):
        user_id = message.from_user.id
        session = await get_session(user_id)
        if not session:
            await message.reply("❌ You need to /login first to use bulk forwarding.")
            return

        bulk_states[user_id] = {"step": "source"}
        await message.reply(
            "📦 **Bulk Forward Setup**\n\n"
            "This will copy ALL existing files from a source channel to your channel.\n\n"
            "⚠️ For 800k+ files this will take many hours — it runs in the background.\n\n"
            "**Step 1:** Send the **source** channel username or ID:\n"
            "Example: `@KuttuBotFiles` or `-1001234567890`\n\n"
            "Send /cancel to abort."
        )

    @app.on_message(filters.command("bulkstatus") & filters.private)
    async def bulkstatus_handler(client: Client, message: Message):
        user_id = message.from_user.id
        from bulk_forwarder import list_user_bulk_jobs
        jobs = list_user_bulk_jobs(user_id)
        if not jobs:
            await message.reply("📊 No bulk forward jobs found. Use /bulkforward to start one.")
            return

        text = "📊 **Bulk Forward Jobs:**\n\n"
        for job in jobs:
            status = "🟢 Running" if job["running"] else ("✅ Done" if job["done"] else "⏹ Stopped")
            text += (
                f"📥 `{job['source']}` → `{job['dest']}`\n"
                f"Status: {status}\n"
                f"✅ Forwarded: `{job['total_forwarded']:,}`\n"
                f"⏭ Skipped: `{job['total_skipped']:,}`\n"
                f"❌ Errors: `{job['total_errors']:,}`\n"
                f"Last msg ID: `{job['last_message_id']}`\n\n"
            )
        await message.reply(text)

    @app.on_message(filters.command("stopbulk") & filters.private)
    async def stopbulk_handler(client: Client, message: Message):
        user_id = message.from_user.id
        from bulk_forwarder import list_user_bulk_jobs, stop_bulk_job
        jobs = list_user_bulk_jobs(user_id)
        running = [j for j in jobs if j["running"]]
        if not running:
            await message.reply("No running bulk jobs to stop.")
            return

        for job in running:
            await stop_bulk_job(job["key"])

        await message.reply(f"⏹ Stopped {len(running)} bulk job(s).")

    @app.on_message(
        filters.private
        & ~filters.command(["start", "help", "login", "logout", "cancel", "addtask",
                            "tasks", "deltask", "pause", "resume", "broadcast", "stats",
                            "bulkforward", "bulkstatus", "stopbulk"])
    )
    async def bulk_conversation_handler(client: Client, message: Message):
        user_id = message.from_user.id

        if user_id not in bulk_states:
            return

        state = bulk_states[user_id]
        step = state.get("step")
        text = (message.text or "").strip()

        if step == "source":
            state["source"] = text
            state["step"] = "dest"
            bulk_states[user_id] = state
            await message.reply(
                f"✅ Source: `{text}`\n\n"
                "**Step 2:** Send your **destination** channel username or ID:\n"
                "Example: `@MyChannel` or `-1001234567890`\n\n"
                "Send /cancel to abort."
            )

        elif step == "dest":
            state["dest"] = text
            state["step"] = "type"
            bulk_states[user_id] = state

            keyboard = InlineKeyboardMarkup([
                [
                    InlineKeyboardButton("🎬 Files + Videos only", callback_data=f"bulk_type_files_{user_id}"),
                    InlineKeyboardButton("📁 All media", callback_data=f"bulk_type_all_{user_id}"),
                ],
                [
                    InlineKeyboardButton("🗂 Documents only", callback_data=f"bulk_type_docs_{user_id}"),
                    InlineKeyboardButton("🎥 Videos only", callback_data=f"bulk_type_video_{user_id}"),
                ],
            ])
            await message.reply(
                f"✅ Destination: `{text}`\n\n"
                "**Step 3:** What to forward?",
                reply_markup=keyboard,
            )

    # --- Type selection callbacks ---

    @app.on_callback_query(filters.regex(r"^bulk_type_files_(\d+)$"))
    async def bulk_type_files_cb(client: Client, cb):
        await _start_bulk(client, cb, ["document", "video"])

    @app.on_callback_query(filters.regex(r"^bulk_type_all_(\d+)$"))
    async def bulk_type_all_cb(client: Client, cb):
        await _start_bulk(client, cb, None)

    @app.on_callback_query(filters.regex(r"^bulk_type_docs_(\d+)$"))
    async def bulk_type_docs_cb(client: Client, cb):
        await _start_bulk(client, cb, ["document"])

    @app.on_callback_query(filters.regex(r"^bulk_type_video_(\d+)$"))
    async def bulk_type_video_cb(client: Client, cb):
        await _start_bulk(client, cb, ["video"])


async def _start_bulk(client: Client, cb, media_types):
    user_id = int(cb.matches[0].group(1))
    if cb.from_user.id != user_id:
        await cb.answer("Not your session.", show_alert=True)
        return
    await cb.answer()

    state = bulk_states.pop(user_id, {})
    source = state.get("source")
    dest = state.get("dest")

    if not source or not dest:
        await cb.message.reply("❌ Missing source or destination. Please restart with /bulkforward.")
        return

    session = await get_session(user_id)
    if not session:
        await cb.message.reply("❌ Not logged in. Use /login first.")
        return

    type_label = "files + videos" if media_types == ["document", "video"] else \
                 "documents only" if media_types == ["document"] else \
                 "videos only" if media_types == ["video"] else "all media"

    await cb.message.reply(
        f"🚀 **Starting bulk forward...**\n\n"
        f"📥 From: `{source}`\n"
        f"📤 To: `{dest}`\n"
        f"📁 Type: {type_label}\n\n"
        f"⚡ Running in background. You'll get progress updates every 200 files.\n"
        f"Use /bulkstatus to check progress anytime.\n"
        f"Use /stopbulk to stop."
    )

    from bulk_forwarder import start_bulk_forward, get_or_create_client_for_user
    user_client = await get_or_create_client_for_user(user_id, session)
    if not user_client:
        await cb.message.reply("❌ Could not start your Telegram session. Try /logout then /login again.")
        return

    key, err = await start_bulk_forward(
        bot=client,
        user_client=user_client,
        user_id=user_id,
        source=source,
        dest=dest,
        media_types=media_types,
        notify_progress=True,
    )
    if err:
        await cb.message.reply(err)
