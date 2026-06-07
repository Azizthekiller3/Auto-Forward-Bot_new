import asyncio
import logging
from pyrogram import Client
from pyrogram.errors import FloodWait, ChannelPrivate, ChatAdminRequired
from pyrogram.enums import MessageMediaType
from helpers import apply_caption

logger = logging.getLogger(__name__)

_bulk_jobs: dict[str, dict] = {}

SAVE_EVERY   = 50    # persist progress every N forwards
NOTIFY_EVERY = 200   # send progress message every N forwards


def job_key(user_id: int, source: str, dest: str) -> str:
    return f"{user_id}_{source}_{dest}"


async def get_or_create_client_for_user(user_id: int, session_string: str) -> Client | None:
    try:
        from forwarder import get_or_create_client
        return await get_or_create_client(user_id, session_string)
    except Exception as e:
        logger.error(f"get_or_create_client_for_user error: {e}")
        return None


async def start_bulk_forward(
    bot: Client,
    user_client: Client,
    user_id: int,
    source: str,
    dest: str,
    media_types: list | None = None,
    notify_progress: bool = True,
    offset_id: int = 0,
) -> tuple[str | None, str | None]:
    """
    Bulk-copy all existing messages from source → dest.
    offset_id=0 starts from the latest message (newest→oldest).
    offset_id=N resumes from before message N.
    """
    key = job_key(user_id, source, dest)

    if key in _bulk_jobs and _bulk_jobs[key]["running"]:
        return None, "⚠️ A bulk job for this pair is already running. Use /bulkstatus to check it."

    progress = {
        "total_forwarded":  0,
        "total_skipped":    0,
        "total_errors":     0,
        "total_duplicates": 0,
        "last_message_id":  offset_id,
        "running": True,
        "done":    False,
        "source":  source,
        "dest":    dest,
        "media_types": media_types,
    }
    _bulk_jobs[key] = {"running": True, "progress": progress}

    task = asyncio.create_task(
        _bulk_forward_worker(
            bot, user_client, user_id, source, dest,
            media_types, progress, key, notify_progress, offset_id,
        )
    )
    _bulk_jobs[key]["task"] = task
    return key, None


async def _bulk_forward_worker(
    bot: Client,
    user_client: Client,
    user_id: int,
    source: str,
    dest: str,
    media_types: list | None,
    progress: dict,
    key: str,
    notify_progress: bool,
    offset_id: int,
):
    from database import (
        save_bulk_job, mark_bulk_job_done,
        is_duplicate, mark_forwarded,
        get_user_settings,
    )

    settings  = await get_user_settings(user_id)
    skip_dup  = settings.get("skip_duplicate", True)

    logger.info(
        f"Bulk forward started: {source} -> {dest} user={user_id} "
        f"offset_id={offset_id} skip_dup={skip_dup}"
    )

    try:
        # Resolve source
        try:
            src_id = int(source) if str(source).lstrip("-").isdigit() else (await user_client.get_chat(source)).id
        except Exception as e:
            await bot.send_message(user_id, f"❌ Cannot access source `{source}`:\n`{e}`")
            _bulk_jobs.pop(key, None)
            return

        # Resolve destination
        try:
            dst_id = int(dest) if str(dest).lstrip("-").isdigit() else (await user_client.get_chat(dest)).id
        except Exception as e:
            await bot.send_message(user_id, f"❌ Cannot access destination `{dest}`:\n`{e}`")
            _bulk_jobs.pop(key, None)
            return

        last_notify_count = 0
        last_save_count   = 0

        history_kwargs: dict = {"chat_id": src_id}
        if offset_id > 0:
            history_kwargs["offset_id"] = offset_id

        async for message in user_client.get_chat_history(**history_kwargs):
            if not progress["running"]:
                break

            msg_id = message.id
            progress["last_message_id"] = msg_id

            if not _should_copy(message, media_types):
                progress["total_skipped"] += 1
                continue

            # Skip-duplicate check
            if skip_dup:
                fuid = _get_file_unique_id(message)
                if fuid and await is_duplicate(key, fuid):
                    progress["total_duplicates"] += 1
                    progress["total_skipped"]    += 1
                    continue

            # Compute caption override
            new_cap = apply_caption(message.caption, settings)

            # Copy with retries
            for attempt in range(6):
                try:
                    if new_cap is not None:
                        await message.copy(dst_id, caption=new_cap)
                    else:
                        await message.copy(dst_id)
                    progress["total_forwarded"] += 1

                    # Record file as forwarded
                    if skip_dup:
                        fuid = _get_file_unique_id(message)
                        if fuid:
                            await mark_forwarded(key, fuid)
                    break

                except FloodWait as e:
                    wait = e.value + 5
                    logger.warning(f"FloodWait {wait}s msg={msg_id}")
                    if notify_progress:
                        try:
                            await bot.send_message(
                                user_id,
                                f"⏳ **Flood wait {wait}s** — rate-limited by Telegram.\n"
                                f"Forwarded: `{progress['total_forwarded']:,}` — resuming automatically...",
                            )
                        except Exception:
                            pass
                    await asyncio.sleep(wait)

                except (ChannelPrivate, ChatAdminRequired) as e:
                    await bot.send_message(
                        user_id,
                        f"❌ **Permission error:** `{e}`\n\n"
                        f"Stopped at message ID `{msg_id}`.\n"
                        f"Forwarded: `{progress['total_forwarded']:,}`\n\n"
                        f"Fix permissions and resume:\n"
                        f"`/resumebulk {source} {dest} {msg_id}`",
                    )
                    progress["running"] = False
                    await save_bulk_job(user_id, source, dest, progress)
                    return

                except Exception as e:
                    logger.error(f"Copy error msg={msg_id} attempt={attempt+1}: {e}")
                    progress["total_errors"] += 1
                    if attempt < 5:
                        await asyncio.sleep(2 ** attempt)
                    break

            total = progress["total_forwarded"]

            # DB save
            if (total - last_save_count) >= SAVE_EVERY:
                last_save_count = total
                try:
                    await save_bulk_job(user_id, source, dest, progress)
                except Exception:
                    pass

            # Progress notification
            if notify_progress and total > 0 and (total - last_notify_count) >= NOTIFY_EVERY:
                last_notify_count = total
                dup_line = f"🔁 Duplicates skipped: `{progress['total_duplicates']:,}`\n" if skip_dup else ""
                try:
                    await bot.send_message(
                        user_id,
                        f"📊 **Bulk Forward Progress**\n\n"
                        f"📥 `{source}` → `{dest}`\n"
                        f"✅ Forwarded: `{total:,}`\n"
                        f"⏭ Skipped: `{progress['total_skipped']:,}`\n"
                        f"{dup_line}"
                        f"❌ Errors: `{progress['total_errors']:,}`\n"
                        f"🔖 Last msg ID: `{msg_id}`\n\n"
                        f"_/stopbulk to pause_",
                    )
                except Exception:
                    pass

            await asyncio.sleep(0.3)

        # ── Finished ───────────────────────────────────────────────────────────
        progress["running"] = False
        if key in _bulk_jobs:
            _bulk_jobs[key]["running"] = False

        progress["done"] = True
        await mark_bulk_job_done(user_id, source, dest)
        dup_line = f"🔁 Duplicates skipped: `{progress['total_duplicates']:,}`\n" if skip_dup else ""
        await bot.send_message(
            user_id,
            f"✅ **Bulk Forward Complete!**\n\n"
            f"📥 `{source}` → `{dest}`\n\n"
            f"✅ Forwarded: `{progress['total_forwarded']:,}`\n"
            f"⏭ Skipped: `{progress['total_skipped']:,}`\n"
            f"{dup_line}"
            f"❌ Errors: `{progress['total_errors']:,}`",
        )

    except asyncio.CancelledError:
        progress["running"] = False
        if key in _bulk_jobs:
            _bulk_jobs[key]["running"] = False
        last_id = progress["last_message_id"]
        try:
            from database import save_bulk_job as _sbj
            await _sbj(user_id, source, dest, progress)
        except Exception:
            pass
        await bot.send_message(
            user_id,
            f"⏹ **Bulk forward paused.**\n\n"
            f"✅ Forwarded: `{progress['total_forwarded']:,}`\n"
            f"🔖 Last message ID: `{last_id}`\n\n"
            f"Resume anytime:\n`/resumebulk {source} {dest} {last_id}`",
        )

    except Exception as e:
        logger.exception(f"Bulk worker crashed: {e}")
        progress["running"] = False
        last_id = progress["last_message_id"]
        try:
            from database import save_bulk_job as _sbj
            await _sbj(user_id, source, dest, progress)
        except Exception:
            pass
        await bot.send_message(
            user_id,
            f"❌ **Bulk forward error:** `{e}`\n\n"
            f"Forwarded: `{progress['total_forwarded']:,}`\n"
            f"🔖 Resume: `/resumebulk {source} {dest} {last_id}`",
        )


# ── Helpers ────────────────────────────────────────────────────────────────────

def _get_file_unique_id(message) -> str | None:
    for attr in ("document", "video", "photo", "audio", "animation", "voice", "video_note", "sticker"):
        obj = getattr(message, attr, None)
        if obj:
            return getattr(obj, "file_unique_id", None)
    return None


def _should_copy(message, media_types: list | None) -> bool:
    if media_types is None:
        return message.media is not None or bool(message.text and message.text.strip())
    type_map = {
        "document":   MessageMediaType.DOCUMENT,
        "video":      MessageMediaType.VIDEO,
        "photo":      MessageMediaType.PHOTO,
        "audio":      MessageMediaType.AUDIO,
        "animation":  MessageMediaType.ANIMATION,
        "voice":      MessageMediaType.VOICE,
        "video_note": MessageMediaType.VIDEO_NOTE,
        "sticker":    MessageMediaType.STICKER,
    }
    allowed = {type_map[t] for t in media_types if t in type_map}
    return message.media in allowed


# ── Job management ─────────────────────────────────────────────────────────────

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
        try:
            await asyncio.wait_for(asyncio.shield(task), timeout=3)
        except Exception:
            pass
    return True


def list_user_bulk_jobs(user_id: int) -> list:
    prefix = f"{user_id}_"
    return [
        {"key": k, **v["progress"]}
        for k, v in _bulk_jobs.items()
        if k.startswith(prefix)
    ]
