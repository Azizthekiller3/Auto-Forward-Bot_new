from pyrogram import Client
from pyrogram.errors import (
    SessionPasswordNeeded,
    PhoneCodeInvalid,
    PhoneCodeExpired,
    FloodWait,
    UserNotParticipant,
    ChannelInvalid,
    PeerIdInvalid,
)
import asyncio
import logging

logger = logging.getLogger(__name__)


async def resolve_chat(client: Client, chat_id_or_username: str):
    """Resolve a chat from username, invite link, or numeric ID."""
    try:
        if chat_id_or_username.lstrip("-").isdigit():
            chat_id = int(chat_id_or_username)
        else:
            chat_id = chat_id_or_username
        chat = await client.get_chat(chat_id)
        return chat
    except Exception as e:
        logger.error(f"resolve_chat error: {e}")
        return None


def task_summary(task: dict) -> str:
    src = task.get("source_chat", "?")
    dst = task.get("dest_chat", "?")
    filters = task.get("filters", {})
    active = "✅ Active" if task.get("active") else "⏸ Paused"
    task_id = str(task.get("_id", ""))

    filter_lines = []
    if filters.get("keywords"):
        filter_lines.append(f"  Keywords: {', '.join(filters['keywords'])}")
    if filters.get("media_only"):
        filter_lines.append("  Media only: Yes")
    if filters.get("text_only"):
        filter_lines.append("  Text only: Yes")
    if filters.get("no_forward_tag"):
        filter_lines.append("  Remove forward tag: Yes")

    filter_text = "\n".join(filter_lines) if filter_lines else "  None"

    return (
        f"📋 Task ID: `{task_id}`\n"
        f"📥 Source: `{src}`\n"
        f"📤 Destination: `{dst}`\n"
        f"🔍 Filters:\n{filter_text}\n"
        f"Status: {active}"
    )


def should_forward(message, filters: dict) -> bool:
    """Decide if a message should be forwarded based on filters."""
    keywords = filters.get("keywords", [])
    media_only = filters.get("media_only", False)
    text_only = filters.get("text_only", False)
    blocked_words = filters.get("blocked_words", [])

    text = message.text or message.caption or ""

    # Blocked words check
    for word in blocked_words:
        if word.lower() in text.lower():
            return False

    # Keyword filter
    if keywords:
        matched = any(kw.lower() in text.lower() for kw in keywords)
        if not matched:
            return False

    # Media-only filter
    if media_only:
        has_media = any([
            message.photo, message.video, message.document,
            message.audio, message.animation, message.sticker,
            message.voice, message.video_note
        ])
        if not has_media:
            return False

    # Text-only filter
    if text_only:
        has_media = any([
            message.photo, message.video, message.document,
            message.audio, message.animation, message.sticker,
        ])
        if has_media:
            return False

    return True
