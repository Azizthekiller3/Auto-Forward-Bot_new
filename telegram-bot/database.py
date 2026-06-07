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


async def get_user(user_id: int):
    db = get_db()
    return await db.users.find_one({"user_id": user_id})


async def add_user(user_id: int, username: str = None, name: str = None):
    db = get_db()
    await db.users.update_one(
        {"user_id": user_id},
        {"$set": {"user_id": user_id, "username": username, "name": name}},
        upsert=True,
    )


async def save_session(user_id: int, session_string: str):
    db = get_db()
    await db.sessions.update_one(
        {"user_id": user_id},
        {"$set": {"user_id": user_id, "session": session_string}},
        upsert=True,
    )


async def get_session(user_id: int):
    db = get_db()
    doc = await db.sessions.find_one({"user_id": user_id})
    return doc["session"] if doc else None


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
    db = get_db()
    cursor = db.tasks.find({"user_id": user_id})
    return await cursor.to_list(length=100)


async def get_task_by_id(task_id: str):
    from bson import ObjectId
    db = get_db()
    try:
        return await db.tasks.find_one({"_id": ObjectId(task_id)})
    except Exception:
        return None


async def delete_task(task_id: str):
    from bson import ObjectId
    db = get_db()
    try:
        await db.tasks.delete_one({"_id": ObjectId(task_id)})
        return True
    except Exception:
        return False


async def update_task_status(task_id: str, active: bool):
    from bson import ObjectId
    db = get_db()
    try:
        await db.tasks.update_one(
            {"_id": ObjectId(task_id)},
            {"$set": {"active": active}},
        )
        return True
    except Exception:
        return False


async def get_all_users():
    db = get_db()
    cursor = db.users.find({})
    return await cursor.to_list(length=None)
