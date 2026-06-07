from pyrogram import Client, filters
from pyrogram.types import Message, InlineKeyboardMarkup, InlineKeyboardButton
from database import get_session, get_bulk_job, get_all_bulk_jobs_for_user
import logging

logger = logging.getLogger(__name__)

# Tracks per-user bulk setup state (separate from login_states)
bulk_states: dict[int, dict] = {}

ALL_COMMANDS = [
    "start", "help", "login", "logout", "cancel",
    "addtask", "tasks", "deltask", "pause", "resume",
    "broadcast", "stats", "settings",
    "bulkforward", "bulkstatus", "stopbulk", "resumebulk",
]


def setup_bulk_handlers(app: Client):

    @app.on_message(filters.command("bulkforward") & filters.private)
    async def bulkforward_handler(client: Client, message: Message):
        user_id = message.from_user.id
        session = await get_session(user_id)
        if not session:
            await message.reply(
                "❌ You need to /login first to use bulk forwarding.\n\n"
                "Bulk forward reads messages from the source channel using YOUR account."
            )
            return

        bulk_states[user_id] = {"step": "source"}
        await message.reply(
            "📦 **Bulk Forward Setup**\n\n"
            "This copies ALL existing files from a source channel to your channel.\n"
            "It runs in the background and survives bot restarts.\n\n"
            "**Step 1:** Send the **source** channel username or ID:\n"
            "• `@ChannelUsername`\n"
            "• `-1001234567890`\n\n"
            "Send /cancel to abort."
        )

    @app.on_message(filters.command("resumebulk") & filters.private)
    async def resumebulk_handler(client: Client, message: Message):
        user_id = message.from_user.id
        session = await get_session(user_id)
        if not session:
            await message.reply("❌ You need to /login first.")
            return

        # Usage: /resumebulk <source> <dest> <message_id>
        args = message.text.split(maxsplit=3)
        if len(args) == 4:
            # All args inline
            _, source, dest, offset_str = args
            try:
                offset_id = int(offset_str)
            except ValueError:
                await message.reply("❌ Invalid message ID. It must be a number.")
                return
            await _launch_bulk(client, message, user_id, session, source, dest, None, offset_id)
            return

        # Check if there's a saved incomplete job from DB
        saved_jobs = await get_all_bulk_jobs_for_user(user_id)
        if not saved_jobs:
            await message.reply(
                "❌ No saved bulk jobs found.\n\n"
                "Usage: `/resumebulk <source> <dest> <message_id>`\n"
                "Example: `/resumebulk @KuttuBotFiles @MyChannel 123456`"
            )
            return

        if len(saved_jobs) == 1:
            job = saved_jobs[0]
            source = job["source"]
            dest = job["dest"]
            offset_id = job.get("last_message_id", 0)
            media_types = job.get("media_types")

            await message.reply(
                f"▶️ **Resuming bulk job**\n\n"
                f"📥 `{source}` → `{dest}`\n"
                f"🔖 From message ID: `{offset_id}`\n"
                f"✅ Previously forwarded: `{job.get('total_forwarded', 0):,}`\n\n"
                f"Running in background..."
            )
            await _launch_bulk(client, message, user_id, session, source, dest, media_types, offset_id)
        else:
            # Multiple jobs — show list
            text = "📋 **Saved bulk jobs** — send the number to resume:\n\n"
            for i, job in enumerate(saved_jobs, 1):
                text += (
                    f"{i}. `{job['source']}` → `{job['dest']}`\n"
                    f"   Last ID: `{job.get('last_message_id', 0)}` | "
                    f"Forwarded: `{job.get('total_forwarded', 0):,}`\n\n"
                )
            bulk_states[user_id] = {"step": "pick_resume", "jobs": saved_jobs}
            await message.reply(text)

    @app.on_message(filters.command("bulkstatus") & filters.private)
    async def bulkstatus_handler(client: Client, message: Message):
        user_id = message.from_user.id
        from bulk_forwarder import list_user_bulk_jobs
        jobs = list_user_bulk_jobs(user_id)

        # Also check DB for jobs not in memory (from before restart)
        db_jobs = await get_all_bulk_jobs_for_user(user_id)

        if not jobs and not db_jobs:
            await message.reply(
                "📊 No bulk forward jobs found.\n"
                "Use /bulkforward to start one."
            )
            return

        text = "📊 **Bulk Forward Status**\n\n"

        if jobs:
            text += "**Active (this session):**\n"
            for job in jobs:
                status = "🟢 Running" if job["running"] else ("✅ Done" if job.get("done") else "⏹ Stopped")
                text += (
                    f"• `{job['source']}` → `{job['dest']}`\n"
                    f"  {status} | ✅ `{job['total_forwarded']:,}` | "
                    f"⏭ `{job['total_skipped']:,}` | ❌ `{job['total_errors']:,}`\n"
                    f"  Last ID: `{job['last_message_id']}`\n\n"
                )

        if db_jobs:
            in_memory_keys = {j["key"] for j in jobs} if jobs else set()
            saved = [j for j in db_jobs if f"{user_id}_{j['source']}_{j['dest']}" not in in_memory_keys]
            if saved:
                text += "**Saved (can resume):**\n"
                for job in saved:
                    text += (
                        f"• `{job['source']}` → `{job['dest']}`\n"
                        f"  ✅ `{job.get('total_forwarded', 0):,}` forwarded | "
                        f"Last ID: `{job.get('last_message_id', 0)}`\n"
                        f"  Resume: `/resumebulk {job['source']} {job['dest']} {job.get('last_message_id', 0)}`\n\n"
                    )

        await message.reply(text)

    @app.on_message(filters.command("stopbulk") & filters.private)
    async def stopbulk_handler(client: Client, message: Message):
        user_id = message.from_user.id
        from bulk_forwarder import list_user_bulk_jobs, stop_bulk_job
        jobs = list_user_bulk_jobs(user_id)
        running = [j for j in jobs if j["running"]]
        if not running:
            await message.reply(
                "No running bulk jobs to stop.\n"
                "Use /bulkstatus to see saved jobs you can resume."
            )
            return

        for job in running:
            await stop_bulk_job(job["key"])

        await message.reply(
            f"⏹ Stopped {len(running)} bulk job(s).\n\n"
            f"Use /bulkstatus to see the last message ID for resuming."
        )

    # ── Conversation catch-all for bulk setup ──────────────────────────────────
    @app.on_message(filters.private & ~filters.command(ALL_COMMANDS))
    async def bulk_conversation_handler(client: Client, message: Message):
        user_id = message.from_user.id

        if user_id not in bulk_states:
            return

        state = bulk_states[user_id]
        step = state.get("step")
        text = (message.text or "").strip()

        if step == "source":
            if not text:
                await message.reply("Please send the channel username or ID.")
                return
            state["source"] = text
            state["step"] = "dest"
            bulk_states[user_id] = state
            await message.reply(
                f"✅ Source: `{text}`\n\n"
                "**Step 2:** Send your **destination** channel username or ID:\n"
                "Send /cancel to abort."
            )

        elif step == "dest":
            if not text:
                await message.reply("Please send the destination channel username or ID.")
                return
            state["dest"] = text
            state["step"] = "type"
            bulk_states[user_id] = state

            keyboard = InlineKeyboardMarkup([
                [
                    InlineKeyboardButton("🎬 Files + Videos", callback_data=f"btype_files_{user_id}"),
                    InlineKeyboardButton("📁 All media", callback_data=f"btype_all_{user_id}"),
                ],
                [
                    InlineKeyboardButton("🗂 Documents only", callback_data=f"btype_docs_{user_id}"),
                    InlineKeyboardButton("🎥 Videos only", callback_data=f"btype_video_{user_id}"),
                ],
            ])
            await message.reply(
                f"✅ Destination: `{text}`\n\n"
                "**Step 3:** What types of content to copy?",
                reply_markup=keyboard,
            )

        elif step == "pick_resume":
            # User picks which saved job to resume
            jobs = state.get("jobs", [])
            try:
                idx = int(text) - 1
                if idx < 0 or idx >= len(jobs):
                    raise ValueError
            except ValueError:
                await message.reply(f"Please send a number between 1 and {len(jobs)}.")
                return

            job = jobs[idx]
            session = await get_session(user_id)
            if not session:
                await message.reply("❌ Not logged in. Use /login first.")
                bulk_states.pop(user_id, None)
                return

            bulk_states.pop(user_id, None)
            offset_id = job.get("last_message_id", 0)
            await message.reply(
                f"▶️ Resuming `{job['source']}` → `{job['dest']}`\n"
                f"From message ID: `{offset_id}`"
            )
            await _launch_bulk(
                client, message, user_id, session,
                job["source"], job["dest"], job.get("media_types"), offset_id
            )

    # ── Type-selection inline callbacks ───────────────────────────────────────

    @app.on_callback_query(filters.regex(r"^btype_files_(\d+)$"))
    async def btype_files_cb(client: Client, cb):
        await _handle_type_cb(client, cb, ["document", "video"])

    @app.on_callback_query(filters.regex(r"^btype_all_(\d+)$"))
    async def btype_all_cb(client: Client, cb):
        await _handle_type_cb(client, cb, None)

    @app.on_callback_query(filters.regex(r"^btype_docs_(\d+)$"))
    async def btype_docs_cb(client: Client, cb):
        await _handle_type_cb(client, cb, ["document"])

    @app.on_callback_query(filters.regex(r"^btype_video_(\d+)$"))
    async def btype_video_cb(client: Client, cb):
        await _handle_type_cb(client, cb, ["video"])


async def _handle_type_cb(client: Client, cb, media_types: list | None):
    """Common handler for all bulk type selection callbacks."""
    if not cb.matches:
        await cb.answer("Invalid callback.", show_alert=True)
        return
    user_id = int(cb.matches[0].group(1))
    if cb.from_user.id != user_id:
        await cb.answer("This is not your session.", show_alert=True)
        return
    await cb.answer()

    state = bulk_states.pop(user_id, {})
    source = state.get("source")
    dest = state.get("dest")

    if not source or not dest:
        await cb.message.reply("❌ Session expired. Please restart with /bulkforward.")
        return

    session = await get_session(user_id)
    if not session:
        await cb.message.reply("❌ Not logged in. Use /login first.")
        return

    type_label = {
        None: "all media",
    }.get(
        None if media_types is None else tuple(media_types),
        " + ".join(media_types) if media_types else "all",
    )
    if media_types == ["document", "video"]:
        type_label = "files + videos"
    elif media_types == ["document"]:
        type_label = "documents only"
    elif media_types == ["video"]:
        type_label = "videos only"
    elif media_types is None:
        type_label = "all media"

    await cb.message.reply(
        f"🚀 **Starting bulk forward...**\n\n"
        f"📥 From: `{source}`\n"
        f"📤 To: `{dest}`\n"
        f"📁 Type: {type_label}\n\n"
        f"Running in background. Progress update every {200} files.\n"
        f"/bulkstatus — check progress\n"
        f"/stopbulk — pause (saves position for resume)"
    )

    await _launch_bulk(client, cb.message, user_id, session, source, dest, media_types, 0)


async def _launch_bulk(
    client: Client,
    message,
    user_id: int,
    session: str,
    source: str,
    dest: str,
    media_types: list | None,
    offset_id: int,
):
    from bulk_forwarder import start_bulk_forward, get_or_create_client_for_user

    user_client = await get_or_create_client_for_user(user_id, session)
    if not user_client:
        await message.reply(
            "❌ Could not start your Telegram session.\n"
            "Try /logout then /login again."
        )
        return

    key, err = await start_bulk_forward(
        bot=client,
        user_client=user_client,
        user_id=user_id,
        source=source,
        dest=dest,
        media_types=media_types,
        notify_progress=True,
        offset_id=offset_id,
    )
    if err:
        await message.reply(err)
