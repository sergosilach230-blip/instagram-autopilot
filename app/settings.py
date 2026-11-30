"""Настройки из файла .env"""
import os
from pathlib import Path
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

CONFIG_DIR = ROOT / "config"
MEDIA_DIR = ROOT / "media"
DATA_DIR = ROOT / "data"
DB_PATH = DATA_DIR / "autopilot.db"
TOKEN_FILE = DATA_DIR / "token.json"

IG_USER_ID = os.getenv("IG_USER_ID", "")
IG_ACCESS_TOKEN = os.getenv("IG_ACCESS_TOKEN", "")
GRAPH_VERSION = os.getenv("GRAPH_VERSION", "v23.0")
APP_SECRET = os.getenv("APP_SECRET", "")
WEBHOOK_VERIFY_TOKEN = os.getenv("WEBHOOK_VERIFY_TOKEN", "change-me")

PUBLIC_BASE_URL = os.getenv("PUBLIC_BASE_URL", "http://localhost:8000").rstrip("/")
DASHBOARD_PASSWORD = os.getenv("DASHBOARD_PASSWORD", "admin")
TIMEZONE = os.getenv("TIMEZONE", "Asia/Tashkent")

ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
CLAUDE_MODEL = os.getenv("CLAUDE_MODEL", "claude-haiku-5-5")

for d in (MEDIA_DIR, DATA_DIR):
    d.mkdir(exist_ok=True)
