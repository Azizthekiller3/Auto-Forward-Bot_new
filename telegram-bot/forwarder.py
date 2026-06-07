from pyrogram import Client
from pyrogram.handlers import MessageHandler
from pyrogram import filters as pyro_filters
from pyrogram.errors import FloodWait, ChatAdminRequired, ChannelPrivate, UserNotParticipant
from database import get_forward_tasks, get_session, get_user_settings
from helpers import should_forward, apply_caption
from config import API_ID, API_HASH
import asyncio
import logging

logger = logging.getLogger(__name__)

# Maps: task_id -> (client, handler_obj, group_int)
_task_handles: dict[str, tuple] = {}

# Maps: user_id -> Pyrogram Client
_user_clients: dict[int, Client] = {}


async def get_or_create_client(user_id: int, session_string: str) -> Client | None:
    """Get existing user client or create and start a new one."""
    if user_id in _user_clients:
        c = _user_clients[user_id]
        try:
            if c.is_connected:
                return c
        except Exception:
            pass
    try:
        c = Client(
            f"user_{user_id}",
            api_id=API_ID,
            api_hash=API_HASH,
            session_string=session_string,
            in_memory=True,
        )
        await c.start()
        _user_clients[user_id] = c
        return c
    except Exception as e:
        logger.error(f"Failed to create client for user {user_id}: {e}")
        return None


async def start_all_tasks():
    """Called on bot startup — resume all active tasks from DB."""
    from database import get_all_users
    users = await get_all_users()
    for user in users:
        user_id = user["user_id"]
        session = await get_session(user_id)
        if session:
            tasks = await get_forward_tasks(user_id)
            for task in tasks:
                if task.get("active"):
                    asyncio.create_task(start_single_task(user_id, session, task))


async def start_user_tasks(user_id: int, session_string: str):
    """Start all active tasks for a user after login."""
    tasks = await get_forward_tasks(user_id)
    for task in tasks:
        if task.get("active"):
            asyncio.create_task(start_single_task(user_id, session_string, task))


async def start_single_task(user_id: int, session_string: str, task: dict):
    """Listen to a source chat and forward matching messages to destination."""
    task_id = str(task["_id"])
    source = task["source_chat"]
    dest   = task["dest_chat"]
    filters_cfg    = task.get("filters", {})
    no_forward_tag = filters_cfg.get("no_forward_tag", False)

    if task_id in _task_handles:
        logger.info(f"Task {task_id} already registered, skipping.")
        return

    client = await get_or_create_client(user_id, session_string)
    if not client:
        logger.warning(f"Could not start task {task_id} — no client")
        return

    logger.info(f"Starting forward task {task_id}: {source} -> {dest}")

    # Resolve chat IDs once at startup
    try:
        src_id = int(source) if str(source).lstrip("-").isdigit() else (await client.get_chat(source)).id
    except Exception as e:
        logger.error(f"Cannot resolve source '{source}' for task {task_id}: {e}")
        return

    try:
        dst_id = int(dest) if str(dest).lstrip("-").isdigit() else (await client.get_chat(dest)).id
    except Exception as e:
        logger.error(f"Cannot resolve dest '{dest}' for task {task_id}: {e}")
        return

    async def message_handler(c: Client, message):
        try:
            # Fresh settings so /settings changes take effect immediately
            user_settings = await get_user_settings(user_id)

            if not should_forward(message, filters_cfg, user_settings):
                return

            use_no_tag = no_forward_tag or not user_settings.get("forward_tag", False)

            if use_no_tag:
                # ── Copy mode (no "Forwarded from" label) ─────────────────
                # Apply caption transformation to media captions
                new_cap = apply_caption(message.caption, user_settings)
                cap = new_cap if new_cap is not None else message.caption

                if message.text:
                    await c.send_message(dst_id, message.text)
                elif message.photo:
                    await c.send_photo(dst_id, message.photo.file_id, caption=cap)
                elif message.video:
                    await c.send_video(dst_id, message.video.file_id, caption=cap)
                elif message.document:
                    await c.send_document(dst_id, message.document.file_id, caption=cap)
                elif message.audio:
                    await c.send_audio(dst_id, message.audio.file_id, caption=cap)
                elif message.animation:
                    await c.send_animation(dst_id, message.animation.file_id, caption=cap)
                elif message.voice:
                    await c.send_voice(dst_id, message.voice.file_id, caption=cap)
                elif message.sticker:
                    await c.send_sticker(dst_id, message.sticker.file_id)
                else:
                    if new_cap is not None:
                        await message.copy(dst_id, caption=new_cap)
                    else:
                        await message.copy(dst_id)
            else:
                # ── Forward mode (keeps "Forwarded from" label) ────────────
                await message.forward(dst_id)

        except FloodWait as e:
            logger.warning(f"FloodWait {e.value}s on task {task_id}")
            await asyncio.sleep(e.value + 2)
        except (ChatAdminRequired, ChannelPrivate, UserNotParticipant) as e:
            logger.error(f"Permission error on task {task_id}: {e}")
        except Exception as e:
            logger.error(f"Error forwarding on task {task_id}: {e}")

    try:
        handler_obj = MessageHandler(message_handler, pyro_filters.chat(src_id))
        h, g = client.add_handler(handler_obj)   # returns (handler, group_int)
        _task_handles[task_id] = (client, h, g)
        logger.info(f"Task {task_id} handler registered for chat {src_id}")
    except Exception as e:
        logger.error(f"Failed to add handler for task {task_id}: {e}")


async def stop_task(task_id: str):
    """Remove the message handler for a specific task."""
    if task_id not in _task_handles:
        return
    client, h, g = _task_handles.pop(task_id)
    try:
        client.remove_handler(h, g)
    except Exception as e:
        logger.debug(f"remove_handler error for task {task_id}: {e}")
    logger.info(f"Stopped task {task_id}")


async def stop_user_tasks(user_id: int):
    """Stop all tasks for a user (e.g., on logout)."""
    tasks = await get_forward_tasks(user_id)
    for task in tasks:
        await stop_task(str(task["_id"]))

    if user_id in _user_clients:
        c = _user_clients.pop(user_id)
        try:
            await c.stop()
        except Exception:
            pass
