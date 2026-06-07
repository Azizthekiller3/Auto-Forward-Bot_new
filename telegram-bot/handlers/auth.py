from pyrogram import Client, filters
from pyrogram.types import Message
from pyrogram.errors import (
    SessionPasswordNeeded,
    PhoneCodeInvalid,
    PhoneCodeExpired,
    FloodWait,
    ApiIdInvalid,
    PhoneNumberInvalid,
)
from database import save_session, get_session, delete_session
from config import API_ID, API_HASH
import asyncio
import logging

logger = logging.getLogger(__name__)

# Track ongoing login states per user
login_states = {}  # user_id -> {"step": ..., "client": ..., "phone": ..., "phone_code_hash": ...}


def setup_auth_handlers(app: Client):
    @app.on_message(filters.command("login") & filters.private)
    async def login_handler(client: Client, message: Message):
        user_id = message.from_user.id

        if not API_ID or not API_HASH:
            await message.reply(
                "⚠️ **API_ID and API_HASH are not configured.**\n\n"
                "Please ask the bot owner to set up `API_ID` and `API_HASH` in the environment secrets.\n\n"
                "Get them from https://my.telegram.org/apps"
            )
            return

        existing = await get_session(user_id)
        if existing:
            await message.reply("✅ You are already logged in. Use /logout to disconnect first.")
            return

        if user_id in login_states:
            del login_states[user_id]

        await message.reply(
            "📱 **Login to Telegram**\n\n"
            "Please send your phone number in international format:\n"
            "Example: `+919876543210`\n\n"
            "Send /cancel to abort."
        )
        login_states[user_id] = {"step": "phone"}

    @app.on_message(filters.command("logout") & filters.private)
    async def logout_handler(client: Client, message: Message):
        user_id = message.from_user.id
        session = await get_session(user_id)
        if not session:
            await message.reply("❌ You are not logged in.")
            return

        # Stop any running forward tasks
        from forwarder import stop_user_tasks
        await stop_user_tasks(user_id)

        await delete_session(user_id)
        if user_id in login_states:
            del login_states[user_id]

        await message.reply("✅ Logged out successfully. All your forwarding tasks have been paused.")

    @app.on_message(filters.command("cancel") & filters.private)
    async def cancel_handler(client: Client, message: Message):
        user_id = message.from_user.id
        cancelled = False

        if user_id in login_states:
            state = login_states.pop(user_id)
            tmp = state.get("client")
            if tmp and tmp.is_connected:
                try:
                    await tmp.disconnect()
                except Exception:
                    pass
            cancelled = True

        # Also clear any in-progress bulk setup state
        from handlers.bulk import bulk_states
        if user_id in bulk_states:
            bulk_states.pop(user_id)
            cancelled = True

        if cancelled:
            await message.reply("❌ Operation cancelled.")
        else:
            await message.reply("Nothing to cancel.")

    @app.on_message(filters.private & ~filters.command([
        "start", "help", "login", "logout", "cancel",
        "addtask", "tasks", "deltask", "pause", "resume",
        "broadcast", "stats", "settings",
        "bulkforward", "bulkstatus", "stopbulk", "resumebulk",
    ]))
    async def conversation_handler(client: Client, message: Message):
        user_id = message.from_user.id

        if user_id not in login_states:
            return

        state = login_states[user_id]
        step = state.get("step")
        text = (message.text or "").strip()

        if step == "phone":
            if not text.startswith("+"):
                await message.reply("❌ Invalid format. Include the country code, e.g. `+919876543210`")
                return

            await message.reply("⏳ Sending OTP...")
            try:
                tmp_client = Client(
                    f"user_{user_id}",
                    api_id=API_ID,
                    api_hash=API_HASH,
                    in_memory=True,
                )
                await tmp_client.connect()
                sent = await tmp_client.send_code(text)
                state["step"] = "otp"
                state["phone"] = text
                state["phone_code_hash"] = sent.phone_code_hash
                state["client"] = tmp_client
                await message.reply(
                    "📨 OTP sent! Please enter the code you received.\n\n"
                    "Format: `1 2 3 4 5` (with spaces) or `12345`\n\n"
                    "Send /cancel to abort."
                )
            except FloodWait as e:
                await message.reply(f"⏳ Flood wait. Please try again in {e.value} seconds.")
                del login_states[user_id]
            except PhoneNumberInvalid:
                await message.reply("❌ Invalid phone number. Please try again.")
                del login_states[user_id]
            except ApiIdInvalid:
                await message.reply("❌ Invalid API_ID/API_HASH. Please contact the bot owner.")
                del login_states[user_id]
            except Exception as e:
                await message.reply(f"❌ Error: {e}")
                del login_states[user_id]

        elif step == "otp":
            code = text.replace(" ", "")
            try:
                tmp_client = state["client"]
                await tmp_client.sign_in(state["phone"], state["phone_code_hash"], code)
                session_string = await tmp_client.export_session_string()
                await tmp_client.disconnect()

                await save_session(user_id, session_string)
                del login_states[user_id]

                # Start forwarding tasks for this user
                from forwarder import start_user_tasks
                asyncio.create_task(start_user_tasks(user_id, session_string))

                await message.reply(
                    "✅ **Successfully logged in!**\n\n"
                    "Your session is saved. You can now use /addtask to set up forwarding."
                )
            except SessionPasswordNeeded:
                state["step"] = "2fa"
                await message.reply(
                    "🔐 Two-factor authentication is enabled.\n"
                    "Please enter your 2FA password:"
                )
            except PhoneCodeInvalid:
                await message.reply("❌ Invalid OTP. Please try again with /login.")
                tmp = state.get("client")
                if tmp and tmp.is_connected:
                    await tmp.disconnect()
                del login_states[user_id]
            except PhoneCodeExpired:
                await message.reply("❌ OTP expired. Please try again with /login.")
                tmp = state.get("client")
                if tmp and tmp.is_connected:
                    await tmp.disconnect()
                del login_states[user_id]
            except Exception as e:
                await message.reply(f"❌ Error: {e}")
                tmp = state.get("client")
                if tmp and tmp.is_connected:
                    await tmp.disconnect()
                del login_states[user_id]

        elif step == "2fa":
            try:
                tmp_client = state["client"]
                await tmp_client.check_password(text)
                session_string = await tmp_client.export_session_string()
                await tmp_client.disconnect()

                await save_session(user_id, session_string)
                del login_states[user_id]

                from forwarder import start_user_tasks
                asyncio.create_task(start_user_tasks(user_id, session_string))

                await message.reply(
                    "✅ **Logged in successfully!**\n\n"
                    "Use /addtask to set up a forwarding rule."
                )
            except Exception as e:
                await message.reply(f"❌ 2FA Error: {e}\nPlease try again with /login.")
                tmp = state.get("client")
                if tmp and tmp.is_connected:
                    await tmp.disconnect()
                del login_states[user_id]

        elif step == "add_source":
            from handlers.tasks import handle_add_source
            await handle_add_source(client, message, state, text)

        elif step == "add_dest":
            from handlers.tasks import handle_add_dest
            await handle_add_dest(client, message, state, text)

        elif step == "add_keywords":
            from handlers.tasks import handle_add_keywords
            await handle_add_keywords(client, message, state, text)

        elif step == "add_blocked":
            from handlers.tasks import handle_add_blocked
            await handle_add_blocked(client, message, state, text)
