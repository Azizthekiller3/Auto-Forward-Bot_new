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
from pyrogram.enums import MessageMediaType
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
    task_filters = task.get("filters", {})
    active = "✅ Active" if task.get("active") else "⏸ Paused"
    task_id = str(task.get("_id", ""))

    filter_lines = []
    if task_filters.get("keywords"):
        filter_lines.append(f"  Keywords: {', '.join(task_filters['keywords'])}")
    if task_filters.get("media_only"):
        filter_lines.append("  Media only: Yes")
    if task_filters.get("text_only"):
        filter_lines.append("  Text only: Yes")
    if task_filters.get("no_forward_tag"):
        filter_lines.append("  Remove forward tag: Yes")
    if task_filters.get("blocked_words"):
        filter_lines.append(f"  Blocked: {', '.join(task_filters['blocked_words'])}")

    filter_text = "\n".join(filter_lines) if filter_lines else "  None"

    return (
        f"📋 Task ID: `{task_id}`\n"
        f"📥 Source: `{src}`\n"
        f"📤 Destination: `{dst}`\n"
        f"🔍 Filters:\n{filter_text}\n"
        f"Status: {active}"
    )


def should_forward(message, task_filters: dict, user_settings: dict | None = None) -> bool:
    """
    Decide if a message should be forwarded.

    task_filters: per-task filter config (keywords, media_only, etc.)
    user_settings: global per-user settings from /settings panel.
                   If None, defaults are used (all types enabled).
    """
    settings = user_settings or {}

    text = message.text or message.caption or ""

    # ── Global type filters (from /settings) ──────────────────────────────
    media = message.media

    if media == MessageMediaType.DOCUMENT and not settings.get("documents", True):
        return False
    if media == MessageMediaType.VIDEO and not settings.get("videos", True):
        return False
    if media == MessageMediaType.PHOTO and not settings.get("photos", True):
        return False
    if media == MessageMediaType.AUDIO and not settings.get("audios", True):
        return False
    if media == MessageMediaType.VOICE and not settings.get("voices", True):
        return False
    if media == MessageMediaType.ANIMATION and not settings.get("animations", True):
        return False
    if media == MessageMediaType.STICKER and not settings.get("stickers", True):
        return False
    if media == MessageMediaType.POLL and not settings.get("polls", True):
        return False
    if media is None and message.text:
        # Text-only message
        if not settings.get("texts", True):
            return False

    # ── Per-task filters ──────────────────────────────────────────────────
    keywords = task_filters.get("keywords", [])
    media_only = task_filters.get("media_only", False)
    text_only = task_filters.get("text_only", False)
    blocked_words = task_filters.get("blocked_words", [])

    # Blocked words
    for word in blocked_words:
        if word.lower() in text.lower():
            return False

    # Keyword filter
    if keywords:
        if not any(kw.lower() in text.lower() for kw in keywords):
            return False

    # Media-only filter
    if media_only:
        has_media = any([
            message.photo, message.video, message.document,
            message.audio, message.animation, message.sticker,
            message.voice, message.video_note,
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
