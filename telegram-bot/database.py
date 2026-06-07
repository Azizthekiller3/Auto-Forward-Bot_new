import motor.motor_asyncio
from config import MONGODB_URI
import logging

logger = logging.getLogger(__name__)

_client = None
_db = None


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


async def get_all_users():
    db = _safe_db()
    if db is None:
        return []
    cursor = db.users.find({})
    return await cursor.to_list(length=None)


# ── Bulk job persistence ──────────────────────────────────────────────────────

async def save_bulk_job(user_id: int, source: str, dest: str, progress: dict):
    """Upsert a bulk job record so it survives restarts."""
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
