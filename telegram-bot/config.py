import os
from dotenv import load_dotenv

load_dotenv()

BOT_TOKEN      = os.environ.get("BOT_TOKEN", "")
API_ID         = int(os.environ.get("API_ID", "0"))
API_HASH       = os.environ.get("API_HASH", "")
MONGODB_URI    = os.environ.get("MONGODB_URI", "")
OWNER_ID       = int(os.environ.get("OWNER_ID", "0"))
SESSION_STRING = os.environ.get("SESSION_STRING", "")


# ── Runtime update helpers ─────────────────────────────────────────────────────

def update_mongodb_uri(uri: str):
    """
    Update MONGODB_URI at runtime, persist it to .env, and reset the DB
    connection so the next DB call picks up the new URI automatically.
    """
    global MONGODB_URI
    MONGODB_URI = uri
    os.environ["MONGODB_URI"] = uri
    _write_env("MONGODB_URI", uri)

    # Reset motor connection so get_db() reconnects with the new URI
    try:
        import database
        database._db = None
        if database._client:
            database._client.close()
        database._client = None
    except Exception:
        pass


def _write_env(key: str, value: str):
    """Write or update a KEY=value line in the local .env file."""
    env_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
    lines: list[str] = []
    if os.path.exists(env_path):
        with open(env_path, "r") as f:
            lines = f.readlines()

    found = False
    for i, line in enumerate(lines):
        if line.startswith(f"{key}="):
            lines[i] = f"{key}={value}\n"
            found = True
            break
    if not found:
        lines.append(f"{key}={value}\n")

    with open(env_path, "w") as f:
        f.writelines(lines)
