"""База данных SQLite"""
import sqlite3
from contextlib import contextmanager
from .settings import DB_PATH

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (          -- страницы Instagram
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,                          -- например perm.men
    ig_user_id TEXT DEFAULT '',
    token TEXT DEFAULT '',
    topic TEXT DEFAULT '',                       -- о чём страница (для подбора видео)
    keywords TEXT DEFAULT '',                    -- через запятую
    hashtags TEXT DEFAULT '',                    -- через пробел
    caption_style TEXT DEFAULT '',
    window_start TEXT DEFAULT '09:00',           -- окно публикаций
    window_end TEXT DEFAULT '22:00',
    interval_min INTEGER DEFAULT 60,             -- шаг слотов
    enabled INTEGER DEFAULT 1,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS posts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id INTEGER,
    draft_id INTEGER,
    media_file TEXT NOT NULL,
    media_type TEXT NOT NULL,          -- IMAGE | REELS | STORIES
    caption TEXT DEFAULT '',
    publish_at TEXT NOT NULL,
    status TEXT DEFAULT 'scheduled',   -- scheduled | publishing | published | error
    error TEXT DEFAULT '',
    ig_media_id TEXT DEFAULT '',
    source TEXT DEFAULT 'panel',
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS drafts (            -- видео из Telegram, ждут решения хозяина
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    media_file TEXT NOT NULL,
    kind TEXT DEFAULT 'video',
    note TEXT DEFAULT '',
    author TEXT DEFAULT '',
    review TEXT DEFAULT '{}',          -- JSON разбора
    selected TEXT DEFAULT '',          -- id страниц через запятую
    status TEXT DEFAULT 'pending',     -- pending | approved | rejected
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS draft_msgs (
    chat_id INTEGER, message_id INTEGER, draft_id INTEGER,
    PRIMARY KEY (chat_id, message_id)
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id INTEGER,
    sender_id TEXT NOT NULL,
    text TEXT DEFAULT '',
    reply TEXT DEFAULT '',
    source TEXT DEFAULT '',
    voice INTEGER DEFAULT 0,
    voice_reply INTEGER DEFAULT 0,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS media_stats (
    media_id TEXT PRIMARY KEY,
    account_id INTEGER,
    caption TEXT, media_type TEXT, permalink TEXT, timestamp TEXT,
    views INTEGER DEFAULT 0, reach INTEGER DEFAULT 0, likes INTEGER DEFAULT 0,
    comments INTEGER DEFAULT 0, saved INTEGER DEFAULT 0, shares INTEGER DEFAULT 0,
    avg_watch_ms INTEGER DEFAULT 0,
    updated_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS sources (           -- откуда пришёл человек в директ
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id INTEGER,
    sender_id TEXT,
    username TEXT DEFAULT '',
    kind TEXT,                          -- story | post | reel | ad | comment | link | direct
    media_id TEXT DEFAULT '',
    url TEXT DEFAULT '',
    ad_id TEXT DEFAULT '',
    title TEXT DEFAULT '',
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS bookings (          -- записи клиентов
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id INTEGER,
    sender_id TEXT DEFAULT '',
    client_name TEXT DEFAULT '',
    phone TEXT DEFAULT '',
    service TEXT DEFAULT '',
    start_at TEXT NOT NULL,
    end_at TEXT DEFAULT '',
    source_kind TEXT DEFAULT 'direct',
    source_media_id TEXT DEFAULT '',
    source_url TEXT DEFAULT '',
    source_title TEXT DEFAULT '',
    ad_id TEXT DEFAULT '',
    via_voice INTEGER DEFAULT 0,
    created_by TEXT DEFAULT 'bot',      -- bot | manual
    calendar_event_id TEXT DEFAULT '',
    status TEXT DEFAULT 'booked',       -- booked | cancelled
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS dm_history (        -- переписка для ИИ-администратора
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id INTEGER, sender_id TEXT, role TEXT, content TEXT, data TEXT DEFAULT '',
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS viewers (           -- наблюдатели: только просмотр
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    password TEXT NOT NULL,
    token TEXT NOT NULL,               -- для коннектора Claude
    pages TEXT DEFAULT '',             -- id страниц через запятую, пусто = все
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS refs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT DEFAULT '',
    note TEXT DEFAULT '',
    analysis TEXT DEFAULT '',
    pages TEXT DEFAULT '',             -- каким нашим страницам подходит
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
"""

MIGRATIONS = [
    "ALTER TABLE posts ADD COLUMN source TEXT DEFAULT 'panel'",
    "ALTER TABLE posts ADD COLUMN account_id INTEGER",
    "ALTER TABLE posts ADD COLUMN draft_id INTEGER",
    "ALTER TABLE messages ADD COLUMN voice INTEGER DEFAULT 0",
    "ALTER TABLE messages ADD COLUMN voice_reply INTEGER DEFAULT 0",
    "ALTER TABLE messages ADD COLUMN account_id INTEGER",
    "ALTER TABLE media_stats ADD COLUMN account_id INTEGER",
    "ALTER TABLE refs ADD COLUMN pages TEXT DEFAULT ''",
    "ALTER TABLE dm_history ADD COLUMN data TEXT DEFAULT ''",
    "ALTER TABLE accounts ADD COLUMN booking_enabled INTEGER DEFAULT 1",
    "ALTER TABLE accounts ADD COLUMN calendar_id TEXT DEFAULT ''",
    "ALTER TABLE accounts ADD COLUMN services TEXT DEFAULT ''",
    "ALTER TABLE accounts ADD COLUMN work_start TEXT DEFAULT '10:00'",
    "ALTER TABLE accounts ADD COLUMN work_end TEXT DEFAULT '20:00'",
    "ALTER TABLE accounts ADD COLUMN work_days TEXT DEFAULT '1,2,3,4,5,6'",
    "ALTER TABLE accounts ADD COLUMN address TEXT DEFAULT ''",
    "ALTER TABLE accounts ADD COLUMN manager_tg TEXT DEFAULT ''",
]


@contextmanager
def conn():
    c = sqlite3.connect(DB_PATH, timeout=30)
    c.row_factory = sqlite3.Row
    try:
        yield c
        c.commit()
    finally:
        c.close()


def init():
    with conn() as c:
        c.executescript(SCHEMA)
        for m in MIGRATIONS:
            try:
                c.execute(m)
            except sqlite3.OperationalError:
                pass


def rows(sql, args=()):
    with conn() as c:
        return [dict(r) for r in c.execute(sql, args).fetchall()]


def one(sql, args=()):
    r = rows(sql, args)
    return r[0] if r else None


def execute(sql, args=()):
    with conn() as c:
        return c.execute(sql, args).lastrowid
