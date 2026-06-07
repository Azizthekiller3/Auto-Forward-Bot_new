from pyrogram import Client, filters
from pyrogram.types import Message, InlineKeyboardMarkup, InlineKeyboardButton
from database import (
    add_forward_task,
    get_forward_tasks,
    delete_task,
    update_task_status,
    get_task_by_id,
    get_session,
)
from helpers import task_summary
from handlers.auth import login_states
import logging

logger = logging.getLogger(__name__)


async def handle_add_source(client, message, state, text):
    user_id = message.from_user.id
    state["source"] = text
    state["step"] = "add_dest"
    login_states[user_id] = state
    await message.reply(
        f"✅ Source set to: `{text}`\n\n"
        "Now send the **destination** chat username, ID, or invite link:\n"
        "(Where messages will be forwarded TO)\n\n"
        "Send /cancel to abort."
    )


async def handle_add_dest(client, message, state, text):
    user_id = message.from_user.id
    state["dest"] = text
    state["step"] = "add_filters"
    login_states[user_id] = state

    keyboard = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🔑 Keywords only", callback_data=f"filter_keywords_{user_id}"),
            InlineKeyboardButton("🖼 Media only", callback_data=f"filter_media_{user_id}"),
        ],
        [
            InlineKeyboardButton("📝 Text only", callback_data=f"filter_text_{user_id}"),
            InlineKeyboardButton("🚫 Block words", callback_data=f"filter_block_{user_id}"),
        ],
        [
            InlineKeyboardButton("🔕 No forward tag", callback_data=f"filter_notag_{user_id}"),
            InlineKeyboardButton("✅ No filters (forward all)", callback_data=f"filter_none_{user_id}"),
        ],
    ])
    await message.reply(
        f"✅ Destination set to: `{text}`\n\n"
        "Choose a **filter** for this forwarding task:\n"
        "(You can combine filters — tap one to configure it, then save)",
        reply_markup=keyboard,
    )


async def handle_add_keywords(client, message, state, text):
    user_id = message.from_user.id
    keywords = [k.strip() for k in text.split(",") if k.strip()]
    state.setdefault("filters", {})["keywords"] = keywords
    state["step"] = "add_filters"
    login_states[user_id] = state

    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("💾 Save Task", callback_data=f"save_task_{user_id}")],
        [InlineKeyboardButton("➕ Add More Filters", callback_data=f"more_filters_{user_id}")],
    ])
    await message.reply(
        f"✅ Keywords set: {', '.join(keywords)}\n\n"
        "Would you like to save the task or add more filters?",
        reply_markup=keyboard,
    )


async def handle_add_blocked(client, message, state, text):
    user_id = message.from_user.id
    blocked = [k.strip() for k in text.split(",") if k.strip()]
    state.setdefault("filters", {})["blocked_words"] = blocked
    state["step"] = "add_filters"
    login_states[user_id] = state

    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("💾 Save Task", callback_data=f"save_task_{user_id}")],
        [InlineKeyboardButton("➕ Add More Filters", callback_data=f"more_filters_{user_id}")],
    ])
    await message.reply(
        f"🚫 Blocked words set: {', '.join(blocked)}\n\n"
        "Would you like to save the task or add more filters?",
        reply_markup=keyboard,
    )


def setup_task_handlers(app: Client):
    @app.on_message(filters.command("addtask") & filters.private)
    async def addtask_handler(client: Client, message: Message):
        user_id = message.from_user.id
        session = await get_session(user_id)
        if not session:
            await message.reply(
                "❌ You need to login first.\nUse /login to connect your Telegram account."
            )
            return

        login_states[user_id] = {"step": "add_source", "filters": {}}
        await message.reply(
            "➕ **Create a Forwarding Task**\n\n"
            "Send the **source** chat username, ID, or invite link:\n"
            "(Where messages will be forwarded FROM)\n\n"
            "Examples:\n"
            "• `@channelname`\n"
            "• `-1001234567890`\n"
            "• `https://t.me/+invitelink`\n\n"
            "Send /cancel to abort."
        )

    @app.on_callback_query(filters.regex(r"^addtask$"))
    async def addtask_cb(client: Client, cb):
        await cb.answer()
        user_id = cb.from_user.id
        session = await get_session(user_id)
        if not session:
            await cb.message.reply("❌ You need to /login first.")
            return
        login_states[user_id] = {"step": "add_source", "filters": {}}
        await cb.message.reply(
            "➕ **Create a Forwarding Task**\n\n"
            "Send the **source** chat username, ID, or invite link:\n"
            "Send /cancel to abort."
        )

    @app.on_message(filters.command("tasks") & filters.private)
    async def tasks_handler(client: Client, message: Message):
        user_id = message.from_user.id
        tasks = await get_forward_tasks(user_id)
        if not tasks:
            await message.reply(
                "📋 You have no forwarding tasks.\nUse /addtask to create one."
            )
            return

        text = f"📋 **Your Forwarding Tasks** ({len(tasks)} total)\n\n"
        for t in tasks:
            text += task_summary(t) + "\n\n---\n\n"

        await message.reply(text)

    @app.on_callback_query(filters.regex(r"^listtasks$"))
    async def listtasks_cb(client: Client, cb):
        await cb.answer()
        user_id = cb.from_user.id
        tasks = await get_forward_tasks(user_id)
        if not tasks:
            await cb.message.reply("📋 You have no forwarding tasks. Use /addtask to create one.")
            return

        text = f"📋 **Your Forwarding Tasks** ({len(tasks)} total)\n\n"
        for t in tasks:
            text += task_summary(t) + "\n\n---\n\n"
        await cb.message.reply(text)

    @app.on_message(filters.command("deltask") & filters.private)
    async def deltask_handler(client: Client, message: Message):
        user_id = message.from_user.id
        args = message.text.split(maxsplit=1)
        if len(args) < 2:
            await message.reply("Usage: /deltask `<task_id>`")
            return

        task_id = args[1].strip()
        task = await get_task_by_id(task_id)
        if not task or task["user_id"] != user_id:
            await message.reply("❌ Task not found or doesn't belong to you.")
            return

        from forwarder import stop_task
        await stop_task(task_id)
        await delete_task(task_id)
        await message.reply(f"✅ Task `{task_id}` deleted.")

    @app.on_message(filters.command("pause") & filters.private)
    async def pause_handler(client: Client, message: Message):
        user_id = message.from_user.id
        args = message.text.split(maxsplit=1)
        if len(args) < 2:
            await message.reply("Usage: /pause `<task_id>`")
            return

        task_id = args[1].strip()
        task = await get_task_by_id(task_id)
        if not task or task["user_id"] != user_id:
            await message.reply("❌ Task not found or doesn't belong to you.")
            return

        from forwarder import stop_task
        await stop_task(task_id)
        await update_task_status(task_id, False)
        await message.reply(f"⏸ Task `{task_id}` paused.")

    @app.on_message(filters.command("resume") & filters.private)
    async def resume_handler(client: Client, message: Message):
        user_id = message.from_user.id
        args = message.text.split(maxsplit=1)
        if len(args) < 2:
            await message.reply("Usage: /resume `<task_id>`")
            return

        task_id = args[1].strip()
        task = await get_task_by_id(task_id)
        if not task or task["user_id"] != user_id:
            await message.reply("❌ Task not found or doesn't belong to you.")
            return

        session = await get_session(user_id)
        if not session:
            await message.reply("❌ You are not logged in. Use /login first.")
            return

        from forwarder import start_single_task
        import asyncio
        await update_task_status(task_id, True)
        asyncio.create_task(start_single_task(user_id, session, task))
        await message.reply(f"▶️ Task `{task_id}` resumed.")

    # --- Filter callback handlers ---

    @app.on_callback_query(filters.regex(r"^filter_none_(\d+)$"))
    async def filter_none_cb(client: Client, cb):
        user_id = int(cb.matches[0].group(1))
        if cb.from_user.id != user_id:
            await cb.answer("Not your session.", show_alert=True)
            return
        await cb.answer()
        await _save_task_from_state(client, cb.message, user_id, {})

    @app.on_callback_query(filters.regex(r"^filter_media_(\d+)$"))
    async def filter_media_cb(client: Client, cb):
        user_id = int(cb.matches[0].group(1))
        if cb.from_user.id != user_id:
            await cb.answer("Not your session.", show_alert=True)
            return
        await cb.answer()
        state = login_states.get(user_id, {})
        state.setdefault("filters", {})["media_only"] = True
        login_states[user_id] = state
        await cb.message.reply("✅ Media-only filter set.")
        await _save_task_from_state(client, cb.message, user_id, state.get("filters", {}))

    @app.on_callback_query(filters.regex(r"^filter_text_(\d+)$"))
    async def filter_text_cb(client: Client, cb):
        user_id = int(cb.matches[0].group(1))
        if cb.from_user.id != user_id:
            await cb.answer("Not your session.", show_alert=True)
            return
        await cb.answer()
        state = login_states.get(user_id, {})
        state.setdefault("filters", {})["text_only"] = True
        login_states[user_id] = state
        await _save_task_from_state(client, cb.message, user_id, state.get("filters", {}))

    @app.on_callback_query(filters.regex(r"^filter_notag_(\d+)$"))
    async def filter_notag_cb(client: Client, cb):
        user_id = int(cb.matches[0].group(1))
        if cb.from_user.id != user_id:
            await cb.answer("Not your session.", show_alert=True)
            return
        await cb.answer()
        state = login_states.get(user_id, {})
        state.setdefault("filters", {})["no_forward_tag"] = True
        login_states[user_id] = state
        await cb.message.reply("✅ 'No forward tag' filter set.")
        await _save_task_from_state(client, cb.message, user_id, state.get("filters", {}))

    @app.on_callback_query(filters.regex(r"^filter_keywords_(\d+)$"))
    async def filter_keywords_cb(client: Client, cb):
        user_id = int(cb.matches[0].group(1))
        if cb.from_user.id != user_id:
            await cb.answer("Not your session.", show_alert=True)
            return
        await cb.answer()
        state = login_states.get(user_id, {})
        state["step"] = "add_keywords"
        login_states[user_id] = state
        await cb.message.reply(
            "🔑 Send the keywords (comma-separated):\n"
            "Example: `bitcoin, crypto, price`"
        )

    @app.on_callback_query(filters.regex(r"^filter_block_(\d+)$"))
    async def filter_block_cb(client: Client, cb):
        user_id = int(cb.matches[0].group(1))
        if cb.from_user.id != user_id:
            await cb.answer("Not your session.", show_alert=True)
            return
        await cb.answer()
        state = login_states.get(user_id, {})
        state["step"] = "add_blocked"
        login_states[user_id] = state
        await cb.message.reply(
            "🚫 Send blocked words (comma-separated):\n"
            "Example: `spam, ad, promo`"
        )

    @app.on_callback_query(filters.regex(r"^save_task_(\d+)$"))
    async def save_task_cb(client: Client, cb):
        user_id = int(cb.matches[0].group(1))
        if cb.from_user.id != user_id:
            await cb.answer("Not your session.", show_alert=True)
            return
        await cb.answer()
        state = login_states.get(user_id, {})
        await _save_task_from_state(client, cb.message, user_id, state.get("filters", {}))

    @app.on_callback_query(filters.regex(r"^more_filters_(\d+)$"))
    async def more_filters_cb(client: Client, cb):
        user_id = int(cb.matches[0].group(1))
        if cb.from_user.id != user_id:
            await cb.answer("Not your session.", show_alert=True)
            return
        await cb.answer()
        keyboard = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("🔑 Keywords", callback_data=f"filter_keywords_{user_id}"),
                InlineKeyboardButton("🖼 Media only", callback_data=f"filter_media_{user_id}"),
            ],
            [
                InlineKeyboardButton("📝 Text only", callback_data=f"filter_text_{user_id}"),
                InlineKeyboardButton("🚫 Block words", callback_data=f"filter_block_{user_id}"),
            ],
            [
                InlineKeyboardButton("🔕 No forward tag", callback_data=f"filter_notag_{user_id}"),
                InlineKeyboardButton("💾 Save now", callback_data=f"save_task_{user_id}"),
            ],
        ])
        await cb.message.reply("Choose additional filters:", reply_markup=keyboard)


async def _save_task_from_state(client, message, user_id: int, filters_dict: dict):
    state = login_states.get(user_id, {})
    source = state.get("source")
    dest = state.get("dest")

    if not source or not dest:
        await message.reply("❌ Missing source or destination. Please restart with /addtask.")
        if user_id in login_states:
            del login_states[user_id]
        return

    task = {
        "source_chat": source,
        "dest_chat": dest,
        "filters": filters_dict,
        "active": True,
    }
    task_id = await add_forward_task(user_id, task)
    task["_id"] = task_id

    if user_id in login_states:
        del login_states[user_id]

    from database import get_session
    session = await get_session(user_id)
    if session:
        from forwarder import start_single_task
        import asyncio
        task_doc = await get_task_by_id(task_id)
        if task_doc:
            asyncio.create_task(start_single_task(user_id, session, task_doc))

    await message.reply(
        f"✅ **Forwarding task created!**\n\n{task_summary(task)}\n\n"
        "The task is now active. Use /tasks to manage your tasks."
    )
