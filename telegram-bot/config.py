import os
from dotenv import load_dotenv

load_dotenv()

BOT_TOKEN = os.environ.get("BOT_TOKEN", "")
API_ID = int(os.environ.get("API_ID", "0"))
API_HASH = os.environ.get("API_HASH", "")
MONGODB_URI = os.environ.get("MONGODB_URI", "")
OWNER_ID = int(os.environ.get("OWNER_ID", "0"))

SESSION_STRING = os.environ.get("SESSION_STRING", "")
