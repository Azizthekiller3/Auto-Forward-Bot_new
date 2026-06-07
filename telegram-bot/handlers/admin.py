from pyrogram import Client, filters
from pyrogram.types import Message
from database import get_all_users
from config import OWNER_ID
import logging

logger = logging.getLogger(__name__)


def setup_admin_handlers(app: Client):
    @app.on_message(filters.command("stats") & filters.private)
    async def stats_handler(client: Client, message: Message):
        if message.from_user.id != OWNER_ID and OWNER_ID != 0:
            return
        users = await get_all_users()
        await message.reply(
            f"📊 **Bot Statistics**\n\n"
            f"👤 Total users: `{len(users)}`\n"
        )

    @app.on_message(filters.command("broadcast") & filters.private)
    async def broadcast_handler(client: Client, message: Message):
        if message.from_user.id != OWNER_ID and OWNER_ID != 0:
            return

        text = message.text.split(None, 1)
        if len(text) < 2:
            await message.reply("Usage: /broadcast `<message>`")
            return

        broadcast_text = text[1]
        users = await get_all_users()

        sent = 0
        failed = 0
        for user in users:
            try:
                await client.send_message(user["user_id"], broadcast_text)
                sent += 1
            except Exception:
                failed += 1

        await message.reply(
            f"✅ Broadcast complete.\n"
            f"Sent: {sent} | Failed: {failed}"
        )
