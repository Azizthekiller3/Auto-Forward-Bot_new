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
login_states: dict[int, dict] = {}


def setup_auth_handlers(app: Client):

    @app.on_message(filters.command("login") & filters.private)
    async def login_handler(client: Client, message: Message):
        user_id = message.from_user.id

        if not API_ID or not API_HASH:
            await message.reply(
                "⚠️ **API_ID and API_HASH are not configured.**\n\n"
                "The bot owner needs to set them in Replit Secrets.\n"
                "Get them at https://my.telegram.org/apps"
            )
            return

        from config import MONGODB_URI
        if not MONGODB_URI:
            await message.reply(
                "⚠️ **No database configured.**\n\n"
                "A MongoDB database is required to store your session.\n\n"
                "Use /settings → 📦 MongoDB to add your URI right here in chat, "
                "or ask the bot owner to add `MONGODB_URI` in Replit Secrets.\n\n"
                "**Get a free MongoDB:**\n"
                "1. Go to mongodb.com/cloud/atlas\n"
                "2. Create a FREE cluster\n"
                "3. Connect → Drivers → copy the URI\n"
                "4. /settings → 📦 MongoDB → Add Mongo URL"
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

        from forwarder import stop_user_tasks
        await stop_user_tasks(user_id)

        await delete_session(user_id)
        login_states.pop(user_id, None)

        await message.reply("✅ Logged out. All your forwarding tasks have been paused.")

    @app.on_message(filters.command("cancel") & filters.private)
    async def cancel_handler(client: Client, message: Message):
        user_id   = message.from_user.id
        cancelled = False

        # Clear login state
        if user_id in login_states:
            state = login_states.pop(user_id)
            tmp = state.get("client")
            if tmp:
                try:
                    if tmp.is_connected:
                        await tmp.disconnect()
                except Exception:
                    pass
            cancelled = True

        # Clear bulk setup state
        try:
            from handlers.bulk import bulk_states
            if user_id in bulk_states:
                bulk_states.pop(user_id)
                cancelled = True
        except Exception:
            pass

        # Clear caption / mongo input states
        try:
            from handlers.settings import caption_states, mongo_states
            if user_id in caption_states:
                caption_states.pop(user_id)
                cancelled = True
            if user_id in mongo_states:
                mongo_states.pop(user_id)
                cancelled = True
        except Exception:
            pass

        await message.reply("❌ Operation cancelled." if cancelled else "Nothing to cancel.")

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
        step  = state.get("step")
        text  = (message.text or "").strip()

        if step == "phone":
            if not text.startswith("+"):
                await message.reply("❌ Include the country code, e.g. `+919876543210`")
                return

            await message.reply("⏳ Sending OTP…")
            try:
                tmp_client = Client(
                    f"user_{user_id}",
                    api_id=API_ID,
                    api_hash=API_HASH,
                    in_memory=True,
                )
                await tmp_client.connect()
                sent = await tmp_client.send_code(text)
                state.update(step="otp", phone=text,
                             phone_code_hash=sent.phone_code_hash,
                             client=tmp_client)
                await message.reply(
                    "📨 OTP sent! Enter the code you received.\n\n"
                    "Format: `1 2 3 4 5` or `12345`\n\n"
                    "Send /cancel to abort."
                )
            except FloodWait as e:
                await message.reply(f"⏳ Flood wait. Try again in {e.value} seconds.")
                login_states.pop(user_id, None)
            except PhoneNumberInvalid:
                await message.reply("❌ Invalid phone number. Please try again.")
                login_states.pop(user_id, None)
            except ApiIdInvalid:
                await message.reply("❌ Invalid API_ID/API_HASH. Contact the bot owner.")
                login_states.pop(user_id, None)
            except Exception as e:
                await message.reply(f"❌ Error: {e}")
                login_states.pop(user_id, None)

        elif step == "otp":
            code = text.replace(" ", "")
            try:
                tmp_client = state["client"]
                await tmp_client.sign_in(state["phone"], state["phone_code_hash"], code)
                session_string = await tmp_client.export_session_string()
                await tmp_client.disconnect()

                await save_session(user_id, session_string)
                login_states.pop(user_id, None)

                from forwarder import start_user_tasks
                asyncio.create_task(start_user_tasks(user_id, session_string))

                await message.reply(
                    "✅ **Successfully logged in!**\n\n"
                    "Use /addtask to set up a forwarding rule."
                )
            except SessionPasswordNeeded:
                state["step"] = "2fa"
                await message.reply(
                    "🔐 Two-factor authentication is enabled.\n"
                    "Enter your 2FA password:"
                )
            except PhoneCodeInvalid:
                await message.reply("❌ Invalid OTP. Try again with /login.")
                await _close_tmp(state)
                login_states.pop(user_id, None)
            except PhoneCodeExpired:
                await message.reply("❌ OTP expired. Try again with /login.")
                await _close_tmp(state)
                login_states.pop(user_id, None)
            except RuntimeError as e:
                # Likely MONGODB_URI not set — show helpful guidance
                if "MONGODB_URI" in str(e):
                    await message.reply(
                        "❌ **No database configured.**\n\n"
                        "OTP was correct but your session can't be saved without a database.\n\n"
                        "Use /settings → 📦 MongoDB to add your URI, then /login again."
                    )
                else:
                    await message.reply(f"❌ Error: {e}")
                await _close_tmp(state)
                login_states.pop(user_id, None)
            except Exception as e:
                await message.reply(f"❌ Error: {e}")
                await _close_tmp(state)
                login_states.pop(user_id, None)

        elif step == "2fa":
            try:
                tmp_client = state["client"]
                await tmp_client.check_password(text)
                session_string = await tmp_client.export_session_string()
                await tmp_client.disconnect()

                await save_session(user_id, session_string)
                login_states.pop(user_id, None)

                from forwarder import start_user_tasks
                asyncio.create_task(start_user_tasks(user_id, session_string))

                await message.reply(
                    "✅ **Logged in successfully!**\n\n"
                    "Use /addtask to set up a forwarding rule."
                )
            except RuntimeError as e:
                if "MONGODB_URI" in str(e):
                    await message.reply(
                        "❌ **No database configured.**\n\n"
                        "Use /settings → 📦 MongoDB to add your URI, then /login again."
                    )
                else:
                    await message.reply(f"❌ 2FA Error: {e}")
                await _close_tmp(state)
                login_states.pop(user_id, None)
            except Exception as e:
                await message.reply(f"❌ 2FA Error: {e}\nTry again with /login.")
                await _close_tmp(state)
                login_states.pop(user_id, None)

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


async def _close_tmp(state: dict):
    tmp = state.get("client")
    if tmp:
        try:
            if tmp.is_connected:
                await tmp.disconnect()
        except Exception:
            pass
