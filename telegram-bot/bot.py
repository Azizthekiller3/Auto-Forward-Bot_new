import asyncio
import logging
import sys
import os

# Add parent directory so imports work when run from root
sys.path.insert(0, os.path.dirname(__file__))

from pyrogram import Client
from config import BOT_TOKEN, API_ID, API_HASH, MONGODB_URI

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[logging.StreamHandler()],
)
logger = logging.getLogger(__name__)


def validate_config():
    errors = []
    if not BOT_TOKEN:
        errors.append("BOT_TOKEN is not set")
    if not API_ID:
        errors.append("API_ID is not set (get from https://my.telegram.org/apps)")
    if not API_HASH:
        errors.append("API_HASH is not set (get from https://my.telegram.org/apps)")
    if not MONGODB_URI:
        errors.append("MONGODB_URI is not set (get a free cluster at https://mongodb.com)")
    return errors


async def main():
    errors = validate_config()

    if errors:
        logger.error("⚠️  Missing configuration:")
        for e in errors:
            logger.error(f"   • {e}")
        logger.error("\nPlease add these to your Replit Secrets and restart.")
        logger.error("Run the bot once configured — it will tell you what's missing.")

    # Bot can still start without API_ID/API_HASH/MONGODB_URI
    # but login and DB features won't work — bot will inform users.
    if not BOT_TOKEN:
        logger.error("BOT_TOKEN is required. Cannot start.")
        return

    # Use a dummy API_ID/HASH if not set (bot-only mode, no user sessions)
    api_id = API_ID if API_ID else 1
    api_hash = API_HASH if API_HASH else "a"

    app = Client(
        "bot_session",
        api_id=api_id,
        api_hash=api_hash,
        bot_token=BOT_TOKEN,
        in_memory=True,
    )

    from handlers.start import setup_start_handlers
    from handlers.auth import setup_auth_handlers
    from handlers.tasks import setup_task_handlers
    from handlers.admin import setup_admin_handlers
    from handlers.bulk import setup_bulk_handlers
    from handlers.settings import setup_settings_handlers

    setup_start_handlers(app)
    setup_auth_handlers(app)
    setup_task_handlers(app)
    setup_admin_handlers(app)
    setup_bulk_handlers(app)
    setup_settings_handlers(app)

    logger.info("Starting Auto Forward Bot...")

    async with app:
        me = await app.get_me()
        logger.info(f"Bot started: @{me.username} ({me.id})")

        if MONGODB_URI and API_ID and API_HASH:
            try:
                from database import ensure_duplicate_index
                await ensure_duplicate_index()
            except Exception as e:
                logger.warning(f"Could not create DB indexes: {e}")

            try:
                from forwarder import start_all_tasks
                await start_all_tasks()
                logger.info("Resumed all active forwarding tasks.")
            except Exception as e:
                logger.error(f"Failed to resume tasks: {e}")
        else:
            logger.warning("DB/API not configured — forwarding tasks not resumed.")

        logger.info("Bot is running. Press Ctrl+C to stop.")
        await asyncio.Event().wait()


if __name__ == "__main__":
    asyncio.run(main())
