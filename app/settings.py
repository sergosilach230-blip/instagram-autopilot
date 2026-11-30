"""Настройки: сначала из панели (data/settings.json), потом из .env"""
import json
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
OVERRIDES_FILE = DATA_DIR / "settings.json"

for d in (MEDIA_DIR, DATA_DIR, MEDIA_DIR / "voice"):
    d.mkdir(exist_ok=True)

# Название, подсказка, секретное ли (секретные не показываем целиком)
FIELDS = {
    "META_APP_ID": ("Meta: ID приложения (App ID)", False),
    "META_CONFIG_ID": ("Meta: ID конфигурации входа (Configuration ID)", False),
    "APP_SECRET": ("Meta: секрет приложения (App Secret)", True),
    "META_LOGIN_MODE": ("Режим входа Meta: unified (новые приложения) или instagram", False),
    "INSTAGRAM_APP_ID": ("Meta: Instagram app ID (только для режима instagram)", False),
    "WEBHOOK_VERIFY_TOKEN": ("Meta: Verify token для вебхука", False),
    "GRAPH_VERSION": ("Версия API Instagram", False),
    "PUBLIC_BASE_URL": ("Адрес сервера (https)", False),
    "DASHBOARD_PASSWORD": ("Пароль панели", True),
    "TIMEZONE": ("Часовой пояс", False),
    "ANTHROPIC_API_KEY": ("Claude (ИИ): ключ", True),
    "CLAUDE_MODEL": ("Claude: модель", False),
    "WHISPER_MODEL": ("Распознавание голосовых на сервере: base (быстро) или small (точнее)", False),
    "OPENAI_API_KEY": ("OpenAI: ключ (не обязательно, платно)", True),
    "ELEVENLABS_API_KEY": ("ElevenLabs: ключ (не обязательно, платно)", True),
    "ELEVENLABS_VOICE_ID": ("ElevenLabs: ID вашего голоса", False),
    "GOOGLE_SERVICE_ACCOUNT_JSON": ("Google: ключ сервисного аккаунта (JSON целиком)", True),
    "GOOGLE_SHEET_ID": ("Google Таблица для записей: ID (из ссылки)", False),
    "TELEGRAM_BOT_TOKEN": ("Telegram: токен бота (от @BotFather)", True),
    "TELEGRAM_ADMIN_IDS": ("Telegram: ID хозяев бота (одобряют посты)", False),
    "TELEGRAM_CHAT_IDS": ("Telegram: ID чатов с видео (добавляются сами)", False),
}

DEFAULTS = {
    "GRAPH_VERSION": "v27.0",
    "META_LOGIN_MODE": "unified",
    "PUBLIC_BASE_URL": "http://localhost:8000",
    "DASHBOARD_PASSWORD": "admin",
    "WEBHOOK_VERIFY_TOKEN": "change-me",
    "TIMEZONE": "Asia/Tashkent",
    "CLAUDE_MODEL": "claude-sonnet-5-5",
    "WHISPER_MODEL": "base",
}


def _overrides() -> dict:
    try:
        return json.loads(OVERRIDES_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def get(key: str) -> str:
    val = _overrides().get(key) or os.getenv(key) or DEFAULTS.get(key, "")
    if key == "GRAPH_VERSION":  # старые версии API Meta постепенно отключает
        try:
            if float(val.lstrip("v")) < 24:
                val = DEFAULTS["GRAPH_VERSION"]
        except ValueError:
            val = DEFAULTS["GRAPH_VERSION"]
    return val.rstrip("/") if key == "PUBLIC_BASE_URL" else val


def set_many(values: dict) -> None:
    data = _overrides()
    for k, v in values.items():
        if k in FIELDS and isinstance(v, str):
            data[k] = v.strip()
    OVERRIDES_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def masked() -> list[dict]:
    out = []
    for key, (label, secret) in FIELDS.items():
        val = get(key)
        shown = (val[:4] + "•••" + val[-3:] if len(val) > 10 else "•••") if (secret and val) else val
        out.append({"key": key, "label": label, "secret": secret, "value": shown, "is_set": bool(val)})
    return out


def _ids(key: str) -> list[int]:
    return [int(x) for x in get(key).replace(" ", "").split(",") if x.strip().lstrip("-").isdigit()]


def admin_ids() -> list[int]:
    return _ids("TELEGRAM_ADMIN_IDS")


def chat_ids() -> list[int]:
    return _ids("TELEGRAM_CHAT_IDS")


def add_chat_id(chat_id: int) -> None:
    ids = chat_ids()
    if chat_id not in ids:
        set_many({"TELEGRAM_CHAT_IDS": ",".join(str(i) for i in ids + [chat_id])})
