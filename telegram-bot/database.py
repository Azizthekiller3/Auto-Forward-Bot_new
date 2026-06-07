import motor.motor_asyncio
from config import MONGODB_URI
import logging

logger = logging.getLogger(__name__)

_client = None
_db = None

# Default per-user filter settings
DEFAULT_SETTINGS = {
    "forward_tag": False,   # False = remove forward tag (copy instead of forward)
    "texts": True,
    "documents": True,
    "videos": True,
    "photos": True,
    "audios": True,
    "voices": True,
    "animations": True,
    "stickers": True,
    "skip_duplicate": True,
    "polls": True,
}


def get_db():
    global _client, _db
    if _db is None:
        if not MONGODB_URI:
            raise RuntimeError("MONGODB_URI is not set. Please add it to your environment secrets.")
        _client = motor.motor_asyncio.AsyncIOMotorClient(MONGODB_URI)
        _db = _client["autoforward"]
    return _db


def _safe_db():
    """Return db or None without raising — used in non-critical paths."""
    try:
        return get_db()
    except RuntimeError:
        return None


# ── Users ────────────────────────────────────────────────────────────────────

async def get_user(user_id: int):
    db = _safe_db()
    if db is None:
        return None
    return await db.users.find_one({"user_id": user_id})


async def add_user(user_id: int, username: str = None, name: str = None):
    db = _safe_db()
    if db is None:
        return
    await db.users.update_one(
        {"user_id": user_id},
        {"$set": {"user_id": user_id, "username": username, "name": name}},
        upsert=True,
    )


async def get_all_users():
    db = _safe_db()
    if db is None:
        return []
    cursor = db.users.find({})
    return await cursor.to_list(length=None)


# ── Sessions ─────────────────────────────────────────────────────────────────

async def save_session(user_id: int, session_string: str):
    db = get_db()  # intentionally raises — login requires DB
    await db.sessions.update_one(
        {"user_id": user_id},
        {"$set": {"user_id": user_id, "session": session_string}},
        upsert=True,
    )


async def get_session(user_id: int):
    db = _safe_db()
    if db is None:
        return None
    try:
        doc = await db.sessions.find_one({"user_id": user_id})
        return doc["session"] if doc else None
    except Exception as e:
        logger.error(f"get_session error: {e}")
        return None


async def delete_session(user_id: int):
    db = get_db()
    await db.sessions.delete_one({"user_id": user_id})


# ── Forward tasks ─────────────────────────────────────────────────────────────

async def add_forward_task(user_id: int, task: dict):
    db = get_db()
    task["user_id"] = user_id
    task["active"] = True
    result = await db.tasks.insert_one(task)
    return str(result.inserted_id)


async def get_forward_tasks(user_id: int):
    db = _safe_db()
    if db is None:
        return []
    cursor = db.tasks.find({"user_id": user_id})
    return await cursor.to_list(length=100)


async def get_task_by_id(task_id: str):
    from bson import ObjectId
    db = _safe_db()
    if db is None:
        return None
    try:
        return await db.tasks.find_one({"_id": ObjectId(task_id)})
    except Exception:
        return None


async def delete_task(task_id: str):
    from bson import ObjectId
    db = _safe_db()
    if db is None:
        return False
    try:
        await db.tasks.delete_one({"_id": ObjectId(task_id)})
        return True
    except Exception:
        return False


async def update_task_status(task_id: str, active: bool):
    from bson import ObjectId
    db = _safe_db()
    if db is None:
        return False
    try:
        await db.tasks.update_one(
            {"_id": ObjectId(task_id)},
            {"$set": {"active": active}},
        )
        return True
    except Exception:
        return False


# ── User settings (global filter toggles) ────────────────────────────────────

async def get_user_settings(user_id: int) -> dict:
    """Return the user's current settings, falling back to defaults."""
    db = _safe_db()
    if db is None:
        return dict(DEFAULT_SETTINGS)
    doc = await db.user_settings.find_one({"user_id": user_id})
    if not doc:
        return dict(DEFAULT_SETTINGS)
    # Merge with defaults so new keys always appear
    settings = dict(DEFAULT_SETTINGS)
    settings.update({k: v for k, v in doc.items() if k in DEFAULT_SETTINGS})
    return settings


async def set_user_setting(user_id: int, key: str, value):
    """Set a single setting key for a user."""
    db = _safe_db()
    if db is None:
        return
    if key not in DEFAULT_SETTINGS:
        return
    await db.user_settings.update_one(
        {"user_id": user_id},
        {"$set": {key: value}},
        upsert=True,
    )


async def toggle_user_setting(user_id: int, key: str) -> bool:
    """Toggle a boolean setting and return the new value."""
    settings = await get_user_settings(user_id)
    new_val = not settings.get(key, DEFAULT_SETTINGS.get(key, True))
    await set_user_setting(user_id, key, new_val)
    return new_val


# ── Skip-duplicate tracking ───────────────────────────────────────────────────

async def ensure_duplicate_index():
    """Create index on forwarded_ids for fast lookups. Call once on startup."""
    db = _safe_db()
    if db is None:
        return
    try:
        await db.forwarded_ids.create_index(
            [("job_key", 1), ("file_unique_id", 1)],
            unique=True,
            background=True,
        )
    except Exception as e:
        logger.debug(f"Index creation skipped: {e}")


async def is_duplicate(job_key: str, file_unique_id: str) -> bool:
    """Return True if this file was already forwarded in this job."""
    db = _safe_db()
    if db is None:
        return False
    doc = await db.forwarded_ids.find_one(
        {"job_key": job_key, "file_unique_id": file_unique_id}
    )
    return doc is not None


async def mark_forwarded(job_key: str, file_unique_id: str):
    """Record that a file was forwarded so future runs can skip it."""
    db = _safe_db()
    if db is None:
        return
    try:
        await db.forwarded_ids.update_one(
            {"job_key": job_key, "file_unique_id": file_unique_id},
            {"$set": {"job_key": job_key, "file_unique_id": file_unique_id}},
            upsert=True,
        )
    except Exception:
        pass  # duplicate key error = already marked, ignore


async def count_forwarded(job_key: str) -> int:
    """Return how many unique files have been marked for this job."""
    db = _safe_db()
    if db is None:
        return 0
    return await db.forwarded_ids.count_documents({"job_key": job_key})


# ── Bulk job persistence ──────────────────────────────────────────────────────

async def save_bulk_job(user_id: int, source: str, dest: str, progress: dict):
    """Upsert a bulk job record so it survives bot restarts."""
    db = _safe_db()
    if db is None:
        return
    key = f"{user_id}_{source}_{dest}"
    await db.bulk_jobs.update_one(
        {"key": key},
        {"$set": {
            "key": key,
            "user_id": user_id,
            "source": source,
            "dest": dest,
            "last_message_id": progress.get("last_message_id", 0),
            "total_forwarded": progress.get("total_forwarded", 0),
            "total_skipped": progress.get("total_skipped", 0),
            "total_errors": progress.get("total_errors", 0),
            "media_types": progress.get("media_types"),
            "done": progress.get("done", False),
        }},
        upsert=True,
    )


async def get_bulk_job(user_id: int, source: str, dest: str) -> dict | None:
    db = _safe_db()
    if db is None:
        return None
    key = f"{user_id}_{source}_{dest}"
    return await db.bulk_jobs.find_one({"key": key})


async def get_all_bulk_jobs_for_user(user_id: int) -> list:
    db = _safe_db()
    if db is None:
        return []
    cursor = db.bulk_jobs.find({"user_id": user_id, "done": False})
    return await cursor.to_list(length=50)


async def mark_bulk_job_done(user_id: int, source: str, dest: str):
    db = _safe_db()
    if db is None:
        return
    key = f"{user_id}_{source}_{dest}"
    await db.bulk_jobs.update_one({"key": key}, {"$set": {"done": True}})
