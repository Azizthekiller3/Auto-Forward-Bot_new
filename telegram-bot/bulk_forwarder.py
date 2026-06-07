import asyncio
import logging
from pyrogram import Client
from pyrogram.errors import FloodWait, ChannelPrivate, ChatAdminRequired
from pyrogram.enums import MessageMediaType

logger = logging.getLogger(__name__)

# Maps: job_key (user_id_source_dest) -> {"running": bool, "task": asyncio.Task, "progress": dict}
_bulk_jobs: dict[str, dict] = {}


def job_key(user_id: int, source: str, dest: str) -> str:
    return f"{user_id}_{source}_{dest}"


async def start_bulk_forward(
    bot: Client,
    user_client: Client,
    user_id: int,
    source: str,
    dest: str,
    media_types: list = None,
    notify_progress: bool = True,
    offset_id: int = 0,
):
    """
    Bulk-copy all existing messages from source to dest.
    media_types: list of strings like ["document","video","photo"] or None for all media.
    offset_id: message ID to start from (for resume).
    """
    key = job_key(user_id, source, dest)

    if key in _bulk_jobs and _bulk_jobs[key]["running"]:
        return None, "⚠️ A bulk job for this source/dest is already running."

    progress = {
        "total_forwarded": 0,
        "total_skipped": 0,
        "total_errors": 0,
        "last_message_id": offset_id,
        "running": True,
        "done": False,
        "source": source,
        "dest": dest,
    }
    _bulk_jobs[key] = {"running": True, "progress": progress}

    task = asyncio.create_task(
        _bulk_forward_worker(bot, user_client, user_id, source, dest, media_types, progress, key, notify_progress)
    )
    _bulk_jobs[key]["task"] = task
    return key, None


async def _bulk_forward_worker(
    bot: Client,
    user_client: Client,
    user_id: int,
    source: str,
    dest: str,
    media_types: list,
    progress: dict,
    key: str,
    notify_progress: bool,
):
    logger.info(f"Bulk forward started: {source} -> {dest} for user {user_id}")

    try:
        # Resolve source
        try:
            if str(source).lstrip("-").isdigit():
                src_id = int(source)
            else:
                chat = await user_client.get_chat(source)
                src_id = chat.id
        except Exception as e:
            await bot.send_message(user_id, f"❌ Cannot access source chat `{source}`:\n`{e}`")
            return

        # Resolve dest
        try:
            if str(dest).lstrip("-").isdigit():
                dst_id = int(dest)
            else:
                chat = await user_client.get_chat(dest)
                dst_id = chat.id
        except Exception as e:
            await bot.send_message(user_id, f"❌ Cannot access destination chat `{dest}`:\n`{e}`")
            return

        BATCH = 200  # notify every N forwards
        last_notify = 0

        async for message in user_client.get_chat_history(src_id):
            if not progress["running"]:
                break

            msg_id = message.id
            progress["last_message_id"] = msg_id

            # Filter by media type
            if not _should_copy(message, media_types):
                progress["total_skipped"] += 1
                continue

            # Forward the message
            forwarded = False
            for attempt in range(5):
                try:
                    await message.copy(dst_id)
                    progress["total_forwarded"] += 1
                    forwarded = True
                    break
                except FloodWait as e:
                    wait = e.value + 5
                    logger.warning(f"FloodWait {wait}s")
                    if notify_progress:
                        await bot.send_message(
                            user_id,
                            f"⏳ Flood wait — pausing for {wait}s...\n"
                            f"Forwarded so far: {progress['total_forwarded']:,}",
                        )
                    await asyncio.sleep(wait)
                except (ChannelPrivate, ChatAdminRequired) as e:
                    await bot.send_message(user_id, f"❌ Permission error: {e}\nBulk job stopped.")
                    progress["running"] = False
                    return
                except Exception as e:
                    logger.error(f"Error copying message {msg_id}: {e}")
                    progress["total_errors"] += 1
                    break

            # Progress notification every BATCH messages
            total_done = progress["total_forwarded"]
            if notify_progress and (total_done - last_notify) >= BATCH and total_done > 0:
                last_notify = total_done
                try:
                    await bot.send_message(
                        user_id,
                        f"📊 **Bulk Forward Progress**\n"
                        f"✅ Forwarded: `{progress['total_forwarded']:,}`\n"
                        f"⏭ Skipped: `{progress['total_skipped']:,}`\n"
                        f"❌ Errors: `{progress['total_errors']:,}`\n"
                        f"Last msg ID: `{msg_id}`\n\n"
                        f"Use /stopbulk to stop anytime.",
                    )
                except Exception:
                    pass

            # Small delay to be gentle on rate limits
            await asyncio.sleep(0.5)

        progress["done"] = True
        progress["running"] = False

        if key in _bulk_jobs:
            _bulk_jobs[key]["running"] = False

        await bot.send_message(
            user_id,
            f"✅ **Bulk Forward Complete!**\n\n"
            f"📥 Source: `{source}`\n"
            f"📤 Destination: `{dest}`\n\n"
            f"✅ Forwarded: `{progress['total_forwarded']:,}`\n"
            f"⏭ Skipped: `{progress['total_skipped']:,}`\n"
            f"❌ Errors: `{progress['total_errors']:,}`",
        )

    except asyncio.CancelledError:
        progress["running"] = False
        if key in _bulk_jobs:
            _bulk_jobs[key]["running"] = False
        await bot.send_message(
            user_id,
            f"⏹ Bulk forward stopped.\n"
            f"✅ Forwarded so far: `{progress['total_forwarded']:,}`\n"
            f"Last message ID: `{progress['last_message_id']}` (use this to resume)",
        )
    except Exception as e:
        logger.error(f"Bulk forward worker error: {e}")
        progress["running"] = False
        await bot.send_message(user_id, f"❌ Bulk forward error: `{e}`")


def _should_copy(message, media_types: list) -> bool:
    if not media_types:
        # Copy everything that has content
        return message.media is not None or message.text
    # Map media type names to Pyrogram enum values
    type_map = {
        "document": MessageMediaType.DOCUMENT,
        "video": MessageMediaType.VIDEO,
        "photo": MessageMediaType.PHOTO,
        "audio": MessageMediaType.AUDIO,
        "animation": MessageMediaType.ANIMATION,
        "voice": MessageMediaType.VOICE,
        "video_note": MessageMediaType.VIDEO_NOTE,
        "sticker": MessageMediaType.STICKER,
    }
    allowed = {type_map[t] for t in media_types if t in type_map}
    return message.media in allowed


async def get_or_create_client_for_user(user_id: int, session_string: str) -> Client | None:
    """Alias used by handlers/bulk.py."""
    from config import API_ID, API_HASH
    if user_id in _bulk_jobs:
        # reuse client from forwarder if available
        pass
    try:
        from forwarder import get_or_create_client
        return await get_or_create_client(user_id, session_string)
    except Exception as e:
        logger.error(f"get_or_create_client_for_user error: {e}")
        return None


def get_bulk_progress(key: str) -> dict | None:
    job = _bulk_jobs.get(key)
    return job["progress"] if job else None


async def stop_bulk_job(key: str) -> bool:
    job = _bulk_jobs.get(key)
    if not job:
        return False
    job["progress"]["running"] = False
    task = job.get("task")
    if task and not task.done():
        task.cancel()
    return True


def list_user_bulk_jobs(user_id: int) -> list:
    results = []
    prefix = f"{user_id}_"
    for key, job in _bulk_jobs.items():
        if key.startswith(prefix):
            results.append({"key": key, **job["progress"]})
    return results
