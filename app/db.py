"""База данных SQLite"""
import sqlite3
from contextlib import contextmanager
from .settings import DB_PATH

SCHEMA = """
CREATE TABLE IF NOT EXISTS posts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    media_file TEXT NOT NULL,
    media_type TEXT NOT NULL,          -- IMAGE | REELS | STORIES
    caption TEXT DEFAULT '',
    publish_at TEXT NOT NULL,
    status TEXT DEFAULT 'scheduled',   -- scheduled | publishing | published | error
    error TEXT DEFAULT '',
    ig_media_id TEXT DEFAULT '',
    source TEXT DEFAULT 'panel',       -- panel | telegram
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sender_id TEXT NOT NULL,
    text TEXT DEFAULT '',
    reply TEXT DEFAULT '',
    source TEXT DEFAULT '',            -- rule | ai | default | skipped | error
    voice INTEGER DEFAULT 0,           -- 1 = клиент прислал голосовое
    voice_reply INTEGER DEFAULT 0,     -- 1 = ответили голосом
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS media_stats (
    media_id TEXT PRIMARY KEY,
    caption TEXT, media_type TEXT, permalink TEXT, timestamp TEXT,
    views INTEGER DEFAULT 0, reach INTEGER DEFAULT 0, likes INTEGER DEFAULT 0,
    comments INTEGER DEFAULT 0, saved INTEGER DEFAULT 0, shares INTEGER DEFAULT 0,
    avg_watch_ms INTEGER DEFAULT 0,
    updated_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS refs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT DEFAULT '',            -- ссылка или имя файла
    note TEXT DEFAULT '',
    analysis TEXT DEFAULT '',
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
"""

MIGRATIONS = [
    "ALTER TABLE posts ADD COLUMN source TEXT DEFAULT 'panel'",
    "ALTER TABLE messages ADD COLUMN voice INTEGER DEFAULT 0",
    "ALTER TABLE messages ADD COLUMN voice_reply INTEGER DEFAULT 0",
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
        for m in MIGRATIONS:  # для баз, созданных прошлой версией
            try:
                c.execute(m)
            except sqlite3.OperationalError:
                pass


def rows(sql, args=()):
    with conn() as c:
        return [dict(r) for r in c.execute(sql, args).fetchall()]


def execute(sql, args=()):
    with conn() as c:
        return c.execute(sql, args).lastrowid
