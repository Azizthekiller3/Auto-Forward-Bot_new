from pyrogram import Client
from pyrogram.errors import FloodWait, ChatAdminRequired, ChannelPrivate, UserNotParticipant
from database import get_forward_tasks, get_session
from helpers import should_forward
from config import API_ID, API_HASH
import asyncio
import logging

logger = logging.getLogger(__name__)

# Maps: user_id -> list of asyncio.Task
_running_tasks: dict[int, list] = {}

# Maps: task_id (str) -> asyncio.Task
_task_handles: dict[str, object] = {}

# Maps: user_id -> Pyrogram Client
_user_clients: dict[int, Client] = {}


async def get_or_create_client(user_id: int, session_string: str) -> Client | None:
    if user_id in _user_clients:
        c = _user_clients[user_id]
        if c.is_connected:
            return c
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
    dest = task["dest_chat"]
    filters_cfg = task.get("filters", {})
    no_forward_tag = filters_cfg.get("no_forward_tag", False)

    client = await get_or_create_client(user_id, session_string)
    if not client:
        logger.warning(f"Could not start task {task_id} — no client")
        return

    logger.info(f"Starting forward task {task_id}: {source} -> {dest}")

    async def message_handler(c: Client, message):
        try:
            if not should_forward(message, filters_cfg):
                return

            if no_forward_tag:
                # Copy without the "Forwarded from" tag
                if message.text:
                    await c.send_message(dest, message.text)
                elif message.caption:
                    if message.photo:
                        await c.send_photo(dest, message.photo.file_id, caption=message.caption)
                    elif message.video:
                        await c.send_video(dest, message.video.file_id, caption=message.caption)
                    elif message.document:
                        await c.send_document(dest, message.document.file_id, caption=message.caption)
                    elif message.audio:
                        await c.send_audio(dest, message.audio.file_id, caption=message.caption)
                    elif message.animation:
                        await c.send_animation(dest, message.animation.file_id, caption=message.caption)
                    else:
                        await message.copy(dest)
                else:
                    await message.copy(dest)
            else:
                await message.forward(dest)

        except FloodWait as e:
            logger.warning(f"FloodWait {e.value}s on task {task_id}")
            await asyncio.sleep(e.value)
        except (ChatAdminRequired, ChannelPrivate, UserNotParticipant) as e:
            logger.error(f"Permission error on task {task_id}: {e}")
        except Exception as e:
            logger.error(f"Error forwarding on task {task_id}: {e}")

    # Register a handler scoped to this source chat
    try:
        from pyrogram import filters as pyro_filters

        # Resolve source chat ID
        try:
            if str(source).lstrip("-").isdigit():
                src_id = int(source)
            else:
                chat = await client.get_chat(source)
                src_id = chat.id
        except Exception as e:
            logger.error(f"Cannot resolve source {source} for task {task_id}: {e}")
            return

        handler = client.add_handler(
            pyro_filters.chat(src_id),
            message_handler,
        )

        # Store so we can remove later
        _task_handles[task_id] = (client, handler, src_id)

    except Exception as e:
        logger.error(f"Failed to add handler for task {task_id}: {e}")


async def stop_task(task_id: str):
    """Remove the handler for a specific task."""
    if task_id in _task_handles:
        client, handler, src_id = _task_handles.pop(task_id)
        try:
            client.remove_handler(*handler)
        except Exception:
            pass
        logger.info(f"Stopped task {task_id}")


async def stop_user_tasks(user_id: int):
    """Stop all tasks for a user (e.g., on logout)."""
    from database import get_forward_tasks
    tasks = await get_forward_tasks(user_id)
    for task in tasks:
        task_id = str(task["_id"])
        await stop_task(task_id)

    # Disconnect user client
    if user_id in _user_clients:
        c = _user_clients.pop(user_id)
        try:
            await c.stop()
        except Exception:
            pass
